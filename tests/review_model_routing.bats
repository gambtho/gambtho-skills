#!/usr/bin/env bats

# The lane review scripts and the prose that points at review-model.
# tests/review_model.bats covers route selection, fallback and identity checks.

load test_helper

setup() {
  setup_package_test
  unset LANES_GATEWAY_REVIEW_ROUTE REVIEW_MODEL_AUTHOR_FAMILY
  SCRIPTS="$REPO_ROOT/skills/lane-coordinator/scripts"
  mkdir -p "$TEST_ROOT/repo"
  git -C "$TEST_ROOT/repo" init -q
  git -C "$TEST_ROOT/repo" config user.email test@example.invalid
  git -C "$TEST_ROOT/repo" config user.name Test
  git -C "$TEST_ROOT/repo" commit --allow-empty -qm initial
  printf 'find bugs\n' >"$TEST_ROOT/prompt.md"
  cd "$TEST_ROOT/repo"
}

set_review_mode() {
  printf '{"mode":"%s"}\n' "$1" >"$TEST_ROOT/repo/.review-model.json"
  git -C "$TEST_ROOT/repo" add .review-model.json
  git -C "$TEST_ROOT/repo" commit -qm "policy $1"
  git -C "$TEST_ROOT/repo" update-ref refs/remotes/origin/main HEAD
  git -C "$TEST_ROOT/repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
}

# A Pi that answers as whichever Copilot model it was asked for.
stub_pi_review() {
  stub_command pi '
    if [ "$1" = auth ]; then
      printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''
      exit 0
    fi
    pwd >"$TEST_ROOT/pi-cwd"
    cat >"$TEST_ROOT/pi-stdin"
    model=""
    while [ "$#" -gt 0 ]; do
      if [ "$1" = --model ]; then model=$2; break; fi
      shift
    done
    bare=${model#github-copilot/}
    printf '\''%s\n'\'' "{\"type\":\"message_end\",\"message\":{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"pi review body\"}],\"provider\":\"github-copilot\",\"model\":\"$bare\",\"stopReason\":\"stop\"}}"
  '
}

record_field() {
  jq -r "$2" <<<"$(sed 's/^REVIEW_MODEL_RECORD=//' "$1")"
}

@test "each lane script reviews with a family other than its assumed author" {
  stub_pi_review
  run bash "$SCRIPTS/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [[ "$output" == *REVIEW_MODEL_RECORD=* ]]
  [ "${lines[-1]}" = 0 ]
  [ "$(cat "$TEST_ROOT/out.md")" = "pi review body" ]
  [ "$(cat "$TEST_ROOT/out.exit")" = 0 ]
  [ "$(record_field "$TEST_ROOT/out.model" '[.author_family,.family,.model,.mode] | join(" ")')" = \
    "claude gpt github-copilot/gpt-6.1-sol microsoft" ]
  grep -q 'find bugs' "$TEST_ROOT/pi-stdin"
  [ "$(cat "$TEST_ROOT/pi-cwd")" = "$(cd "$TEST_ROOT/repo" && pwd -P)" ]

  run bash "$SCRIPTS/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(record_field "$TEST_ROOT/out.model" '[.author_family,.family] | join(" ")')" = "gpt mai" ]

  run bash "$SCRIPTS/pi-review.sh" gemini "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(record_field "$TEST_ROOT/out.model" '[.author_family,.family] | join(" ")')" = "gemini gpt" ]
}

@test "a lane shortcut can override its assumed author family" {
  stub_pi_review
  REVIEW_MODEL_AUTHOR_FAMILY=mai-code-2 run bash "$SCRIPTS/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(record_field "$TEST_ROOT/out.model" '[.author_family,.family] | join(" ")')" = "mai gpt" ]
}

@test "a failed rerun does not leave the earlier review, record or status behind" {
  stub_pi_review
  run bash "$SCRIPTS/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ -s "$TEST_ROOT/out.md" ] && [ -s "$TEST_ROOT/out.model" ]

  stub_command pi '
    if [ "$1" = auth ]; then
      printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''
      exit 0
    fi
    cat >/dev/null
    echo "not json"
  '
  run bash "$SCRIPTS/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 70 ]
  [[ "$output" == *"review incomplete"* ]]
  [ "$(cat "$TEST_ROOT/out.exit")" = 70 ]
  [ ! -e "$TEST_ROOT/out.md" ]
  [ ! -e "$TEST_ROOT/out.model" ]
  grep -q 'malformed Pi output' "$TEST_ROOT/out.stderr"
}

@test "relative and dash-prefixed paths resolve from the caller's directory" {
  stub_pi_review
  mkdir "$TEST_ROOT/repo/subdir"
  (cd "$TEST_ROOT/repo/subdir" && bash "$SCRIPTS/pi-review.sh" claude ../../prompt.md -out)
  [ "$(cat "$TEST_ROOT/repo/subdir/-out.md")" = "pi review body" ]
  [ "$(cat "$TEST_ROOT/repo/subdir/-out.exit")" = 0 ]
}

@test "lane scripts reject bad arguments and unsafe prefixes" {
  local script
  for script in codex-review.sh claude-review.sh; do
    run bash "$SCRIPTS/$script"
    [ "$status" -eq 2 ]
    [[ "$output" == *"usage: $script"* ]]
    run bash "$SCRIPTS/$script" "$TEST_ROOT/missing.md" "$TEST_ROOT/out"
    [ "$status" -eq 2 ]
    [[ "$output" == *"prompt file not readable"* ]]
    run bash "$SCRIPTS/$script" "$TEST_ROOT/prompt.md" "$TEST_ROOT/nodir/out"
    [ "$status" -eq 2 ]
    [[ "$output" == *"output directory missing"* ]]
    ln -sf "$TEST_ROOT/prompt.md" "$TEST_ROOT/alias.stderr"
    run bash "$SCRIPTS/$script" "$TEST_ROOT/prompt.md" "$TEST_ROOT/alias"
    [ "$status" -eq 2 ]
    [[ "$output" == *"would overwrite the prompt"* ]]
  done
  run bash "$SCRIPTS/pi-review.sh" claude "$TEST_ROOT/prompt.md"
  [ "$status" -eq 2 ]
  [[ "$output" == *"usage: pi-review.sh"* ]]
  [ "$(<"$TEST_ROOT/out.exit")" = 2 ]
  [ "$(<"$TEST_ROOT/alias.stderr")" = 'find bugs' ]
}

@test "preflight clears all stale sidecars and records failure for each wrapper" {
  local script suffix failure prompt root
  mkdir "$TEST_ROOT/outside"
  export GIT_CEILING_DIRECTORIES="$TEST_ROOT"
  for script in claude codex pi; do
    set --
    if [[ "$script" == pi ]]; then set -- claude; fi
    for failure in missing-prompt invalid-root; do
      prompt="$TEST_ROOT/prompt.md" root="$TEST_ROOT/repo"
      case "$failure" in
        missing-prompt) prompt="$TEST_ROOT/missing" ;;
        invalid-root) root="$TEST_ROOT/outside" ;;
      esac
      for suffix in md model stderr; do printf 'old\n' >"$TEST_ROOT/out.$suffix"; done
      printf '0\n' >"$TEST_ROOT/out.exit"
      cd "$root"
      run bash "$SCRIPTS/$script-review.sh" "$@" "$prompt" "$TEST_ROOT/out"
      [ "$status" -eq 2 ]
      [ "$(<"$TEST_ROOT/out.exit")" = 2 ]
      [ ! -e "$TEST_ROOT/out.md" ]
      [ ! -e "$TEST_ROOT/out.model" ]
      if [[ "$failure" == invalid-root ]]; then
        grep -q 'not an existing Git worktree root' "$TEST_ROOT/out.stderr"
      else
        [ ! -e "$TEST_ROOT/out.stderr" ]
      fi
    done
  done
}

@test "blocked cleanup never reports success or writes through a blocked receipt" {
  mkdir "$TEST_ROOT/out.md"
  printf '0\n' >"$TEST_ROOT/out.exit"
  printf 'old model\n' >"$TEST_ROOT/out.model"
  run bash "$SCRIPTS/pi-review.sh" claude "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 2 ]
  [ "$(<"$TEST_ROOT/out.exit")" = 2 ]
  [ ! -e "$TEST_ROOT/out.model" ]
  [ -d "$TEST_ROOT/out.md" ]
  rm "$TEST_ROOT/out.exit"
  mkdir "$TEST_ROOT/out.exit"
  printf 'leave alone\n' >"$TEST_ROOT/out.exit/marker"
  run bash "$SCRIPTS/pi-review.sh" claude "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 2 ]
  [ "$(<"$TEST_ROOT/out.exit/marker")" = 'leave alone' ]
}

@test "Codex sandbox failure in a completed stream invalidates the review" {
  set_review_mode open-source
  stub_command codex 'printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"command_execution","exit_code":1,"aggregated_output":"bwrap: setting up uid map: Permission denied"}}'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"body"}}'\'' '\''{"type":"turn.completed"}'\'''
  run bash "$SCRIPTS/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 70 ]
  [[ "$output" == *'codex sandbox -- true'* ]]
  [ "$(<"$TEST_ROOT/out.exit")" = 70 ]
  [ ! -e "$TEST_ROOT/out.md" ]
  [ ! -e "$TEST_ROOT/out.model" ]
}

@test "receipt write failure stops a completed review from publishing evidence" {
  stub_command pi '
    if [ "$1" = auth ]; then
      printf '\''%s\n'\'' '\''{"status":"ready","provider":"github-copilot"}'\''
      exit 0
    fi
    mkdir "$TEST_ROOT/out.exit"
    printf '\''%s\n'\'' '\''{"type":"message_end","message":{"role":"assistant","content":"body","provider":"github-copilot","model":"gpt-6.1-sol","stopReason":"stop"}}'\''
  '
  run bash "$SCRIPTS/pi-review.sh" claude "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 70 ]
  [[ "$output" != *REVIEW_MODEL_RECORD=* ]]
  [ ! -e "$TEST_ROOT/out.md" ]
  [ ! -e "$TEST_ROOT/out.model" ]
}

@test "the route file is the only place a route's model ID is written" {
  run rg -n 'gpt-6\.1-sol|gpt-6-astra|mai-code-2|claude-opus-[0-9]' \
    "$REPO_ROOT/skills" "$REPO_ROOT/references" "$REPO_ROOT/prompts" \
    --glob '!review-models.json' --glob '!review-model' --glob '!review-model-routing.md'
  [ "$status" -eq 1 ]
}

@test "review workflows run the shared program and name no other implementation" {
  local skill
  for skill in second-opinion-core adversarial-review cold-read pr-closeout polish-core; do
    grep -Fq 'review-model-routing.md' "$REPO_ROOT/skills/$skill/SKILL.md"
    grep -Eiq 'actual|resolved model' "$REPO_ROOT/skills/$skill/SKILL.md"
  done
  run rg -n 'DOTFILES|helper-absent|REVIEW_MODEL_EXPLICIT_MODEL' \
    "$REPO_ROOT/references/review-model-routing.md" \
    "$REPO_ROOT/skills/second-opinion-core" "$REPO_ROOT/skills/adversarial-review" \
    "$REPO_ROOT/skills/cold-read" "$REPO_ROOT/skills/polish-core/SKILL.md" \
    "$REPO_ROOT/skills/pr-closeout" "$REPO_ROOT/skills/lane-coordinator/references/harness-notes.md"
  [ "$status" -eq 1 ]
  run python3 - "$REPO_ROOT/references/review-model-routing.md" <<'PY'
from pathlib import Path
import sys
text = " ".join(Path(sys.argv[1]).read_text().split())
for phrase in (
    "skills/lane-coordinator/scripts/review-model", "review-models.json", "open-source",
    "microsoft", "GitHub Copilot", "model_observed", "A nonzero result is final",
    "not the model running the session", "merge-base", "MAI is its own family",
):
    assert phrase in text, phrase
PY
  [ "$status" -eq 0 ]
}

@test "a failed review is never replaced by another reviewer" {
  run python3 - "$REPO_ROOT/skills" <<'PY'
from pathlib import Path
import sys
skills = Path(sys.argv[1])
def words(name):
    return " ".join((skills / name / "SKILL.md").read_text().split())
assert "Any nonzero result is incomplete or blocked" in words("second-opinion-core")
assert "do not start a replacement reviewer" in words("second-opinion-core")
assert "A nonzero result is final: return `INCOMPLETE`" in words("adversarial-review")
assert "do not dispatch a replacement subagent" in words("polish-core")
PY
  [ "$status" -eq 0 ]
}

@test "review docs distinguish the prompt input from the review output" {
  for doc in references/review-model-routing.md skills/cold-read/SKILL.md skills/second-opinion-core/SKILL.md; do
    grep -Eq '`--prompt-file` is the input' "$REPO_ROOT/$doc"
    grep -Eq '`--body-file` is the output' "$REPO_ROOT/$doc"
  done
}
