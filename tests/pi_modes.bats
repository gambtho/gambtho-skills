#!/usr/bin/env bats
# Prompt and skill text checks for Pi subagent dispatch. The Pi configuration
# and agent-definition checks stay in gambtho/dotfiles.

load test_helper

setup() {
  setup_package_test
}

@test "PR review fan-out uses only read-only named agent types" {
  local prompt="$REPO_ROOT/prompts/review-prs.md"
  run grep -F 'partition the selected PRs into `rush`, `inspector` and `deep` groups' "$prompt"
  [ "$status" -eq 0 ]
  run grep -F '| Medium | `inspector` |' "$prompt"
  [ "$status" -eq 0 ]
  run rg -n 'subagent_type: smart|`smart` group|`rush`, `smart`' "$prompt"
  [ "$status" -eq 1 ]
  run grep -F 'never mix PRs requiring different `subagent_type` values' "$prompt"
  [ "$status" -eq 0 ]
  run grep -F 'up to 2 sibling calls when `RATE_LIMITED=true`' "$prompt"
  [ "$status" -eq 0 ]
}

@test "PR discovery checks review and conversation authors before excluding candidates" {
  run python3 - "$REPO_ROOT/prompts/review-prs.md" <<'PY'
from pathlib import Path
import sys

phase = Path(sys.argv[1]).read_text().split("### 4a:", 1)[1].split("### 4c:", 1)[0]
graphql, rest = phase.split("**Fallback**:", 1)
assert "capped at 50" in graphql and "All {N} open PRs" not in graphql
assert graphql.count("nodes { author { __typename } }") == 2
assert "totalCount" not in graphql
assert "hasNextPage: true" in graphql
assert "/pulls/$pr/reviews" in rest and "/issues/$pr/comments" in rest
assert "APPROVED, DISMISSED]" in graphql and '.state == "DISMISSED"' in rest
assert rest.count('.user.type != null and .user.type != "Bot"') == 2
PY
  [ "$status" -eq 0 ]
}

@test "Pi workflows contain no Amp batch or mode contract" {
  run rg -n 'tasks:|one `subagent` tool call|mode `(rush|smart|deep|review)`|one parallel call' \
    "$REPO_ROOT/skills/second-opinion-core/SKILL.md" \
    "$REPO_ROOT/prompts/fix-pr.md" \
    "$REPO_ROOT/prompts/review-prs.md" \
    "$REPO_ROOT/skills/polish-core/SKILL.md" \
    "$REPO_ROOT/skills/improve/references/platforms.md"
  [ "$status" -eq 1 ]
}

@test "Pi fan-out workflows dispatch sibling agents and poll without blocking" {
  local workflow
  for workflow in \
    "$REPO_ROOT/prompts/fix-pr.md" \
    "$REPO_ROOT/prompts/review-prs.md" \
    "$REPO_ROOT/skills/polish-core/SKILL.md" \
    "$REPO_ROOT/skills/improve/references/platforms.md"; do
    run grep -F 'run_in_background: true' "$workflow"
    [ "$status" -eq 0 ]
    run grep -F 'references/subagent-collection.md' "$workflow"
    [ "$status" -eq 0 ]
  done

  local budget="$REPO_ROOT/references/subagent-collection.md"
  for clause in 'per dispatch batch' 'first call in the batch' 'user-specified collection duration' \
    'get_subagent_result({ agent_id, wait: false })' 'late/incomplete' 'does not cancel'; do
    grep -Fq "$clause" "$budget"
  done

  run rg -n 'wait: true|after (90 seconds|5 minutes)|agent timed out' \
    "$REPO_ROOT/prompts/fix-pr.md" \
    "$REPO_ROOT/prompts/review-prs.md" \
    "$REPO_ROOT/skills/polish-core/SKILL.md" \
    "$REPO_ROOT/skills/improve/references/platforms.md"
  [ "$status" -eq 1 ]
}

@test "second opinion dispatches one described named reviewer" {
  local prompt="$REPO_ROOT/skills/second-opinion-core/SKILL.md"
  run grep -F 'ordered' "$prompt"
  [ "$status" -eq 0 ]
  run grep -F 'description' "$prompt"
  [ "$status" -eq 0 ]
  run grep -F 'one foreground `subagent` call' "$prompt"
  [ "$status" -eq 0 ]
}

@test "design red-team is opt-in and preserves the one-review default" {
  run python3 - "$REPO_ROOT" <<'PY'
from pathlib import Path
import sys

skills = Path(sys.argv[1]) / "skills"
opinion = (skills / "second-opinion-core/SKILL.md").read_text()
adversarial = (skills / "adversarial-review/SKILL.md").read_text()
opinion_words = " ".join(opinion.split())
for phrase in (
    "--design-red-team",
    "off by default",
    "reuse the existing two-reviewer dispatch in `adversarial-review`",
    "CONSENSUS",
    "A-ONLY",
    "B-ONLY",
    "Sol and Astra are the same GPT family",
    "fail closed",
    "COUNTEREXAMPLE FOUND",
    "NO CONFIRMED COUNTEREXAMPLE",
    "INCOMPLETE takes precedence",
):
    assert phrase in opinion_words, phrase
assert "pinned design plus its source repositories" in adversarial
assert "one isolated subagent" in opinion
assert "Review a design document or implementation plan against the actual repository using one isolated subagent" in opinion_words
PY
  [ "$status" -eq 0 ]
}

@test "review workflows distinguish MAI and verify resolved model families" {
  run python3 - "$REPO_ROOT" <<'PY'
from pathlib import Path
import sys

skills = Path(sys.argv[1]) / "skills"
for name in ("second-opinion-core", "adversarial-review"):
    text = (skills / name / "SKILL.md").read_text()
    for phrase in (
        "review-model routing contract",
        "MAI is its own family, distinct from GPT, Claude, Gemini and Grok",
        "same-family", "cannot resolve", "actual resolved model", "unknown",
    ):
        assert phrase in text, (name, phrase)
adversarial = (skills / "adversarial-review/SKILL.md").read_text()
assert "B's family must differ from A's" in adversarial
assert "return INCOMPLETE" in adversarial
PY
  [ "$status" -eq 0 ]
}

@test "personal workflows route review-only work through read-only agents" {
  local workflow
  for workflow in \
    "$REPO_ROOT/prompts/fix-pr.md"; do
    run grep -F 'subagent_type: deep' "$workflow"
    [ "$status" -eq 0 ]
    run grep -F 'subagent_type: smart' "$workflow"
    [ "$status" -eq 1 ]
  done

  run grep -F 'Choose a read-only review role' \
    "$REPO_ROOT/skills/pr-closeout/references/project-review-contract.md"
  [ "$status" -eq 0 ]
  run rg -n 'subagent_type: deep' \
    "$REPO_ROOT/skills/improve/references/platforms.md"
  [ "$status" -eq 0 ]

  run rg -n 'github-copilot/(claude-(haiku|sonnet)|gpt-5\.6)' \
    "$REPO_ROOT/prompts" \
    "$REPO_ROOT/skills"
  [ "$status" -eq 1 ]
}
