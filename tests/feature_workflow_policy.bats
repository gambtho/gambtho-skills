#!/usr/bin/env bats

load test_helper

setup() {
  setup_package_test
  BLINDSPOT_SKILL="$REPO_ROOT/skills/blindspot-pass/SKILL.md"
  POLISH_SKILL="$REPO_ROOT/skills/polish-core/SKILL.md"
  EXPLAINER_SKILL="$REPO_ROOT/skills/change-explainer/SKILL.md"
}

@test "personal skills advertise their automatic workflow phases" {
  run grep -F "Use proactively during discovery for non-trivial work" "$BLINDSPOT_SKILL"
  [ "$status" -eq 0 ]

  run grep -F "Run proactively with --fix after non-trivial implementation" "$POLISH_SKILL"
  [ "$status" -eq 0 ]

  run grep -F "Use proactively after polish and fresh verification" "$EXPLAINER_SKILL"
  [ "$status" -eq 0 ]

  run grep -F "Run proactively after writing or substantially revising a non-trivial spec or implementation plan" \
    "$REPO_ROOT/skills/second-opinion-core/SKILL.md"
  [ "$status" -eq 0 ]
}

@test "blindspot workflow pauses only for material unresolved decisions" {
  run grep -F "Automatic workflow mode" "$BLINDSPOT_SKILL"
  [ "$status" -eq 0 ]
  run grep -F "findings and continue into design for routine work. Pause only when an" "$BLINDSPOT_SKILL"
  [ "$status" -eq 0 ]
}

@test "design discovery publishes a compact source-checked ledger" {
  run python3 - "$REPO_ROOT" <<'PY'
from pathlib import Path
import sys

root = Path(sys.argv[1])
blindspot = (root / "skills/blindspot-pass/SKILL.md").read_text()
plan = (root / "skills/implementation-plan/SKILL.md").read_text()
for phrase in (
    "Ground-truth ledger",
    "assumption or question",
    "where it was checked",
    "what is still unknown",
    "before the first cross-family review",
    "reviewer sees the ledger",
):
    assert phrase in blindspot, phrase
assert "blindspot-pass" in plan
assert "ground-truth ledger" in plan.lower()
assert "If no ledger exists, create one from the inspected assumptions" in plan
PY
  [ "$status" -eq 0 ]
}

@test "design review synthesizes simpler alternatives and finding dispositions" {
  run python3 - "$REPO_ROOT" <<'PY'
from pathlib import Path
import sys

root = Path(sys.argv[1])
opinion = (root / "skills/second-opinion-core/SKILL.md").read_text()
plan = (root / "skills/implementation-plan/SKILL.md").read_text()
for phrase in (
    "Simpler design?",
    "fewer parts, states, commands, flags, files or moving pieces",
    "Invariant over patches",
    "simplify the design or invariant",
    "local guard",
    "reject",
    "by the authoring model",
):
    assert phrase in opinion, phrase
assert "second-opinion-core" in plan
assert "Simpler design?" in plan
PY
  [ "$status" -eq 0 ]
}

@test "change explainer limits knowledge checks to substantial changes" {
  run grep -F "For substantial changes, include exactly five questions" "$EXPLAINER_SKILL"
  [ "$status" -eq 0 ]
  run grep -F "about the change, without answers. For routine non-trivial changes, omit the" "$EXPLAINER_SKILL"
  [ "$status" -eq 0 ]
}

@test "overnight workflow requires permission preflight and restoration" {
  local skill="$REPO_ROOT/skills/overnight-improve/SKILL.md"
  local preflight="$REPO_ROOT/skills/overnight-improve/references/preflight-checklist.md"
  run rg -n '/permission-system|YOLO' "$skill" "$preflight"
  [ "$status" -eq 0 ]
  run rg -n '/reload|new Pi session' "$skill" "$preflight"
  [ "$status" -eq 0 ]
  run grep -F '/sandbox' "$skill" "$preflight"
  [ "$status" -eq 1 ]
  run grep -F 'representative' "$preflight"
  [ "$status" -eq 0 ]
  run grep -F 'linked worktree' "$preflight"
  [ "$status" -eq 0 ]
  run rg -n 'blocked|prompt timeout|permission deny' "$skill" "$preflight"
  [ "$status" -eq 0 ]
  run rg -n 'disable.*YOLO|YOLO.*off' "$skill" "$preflight"
  [ "$status" -eq 0 ]
  run grep -F 'before every early exit' "$skill" "$preflight"
  [ "$status" -eq 0 ]
}

@test "overnight uses the remote base and cleans untracked files on rollback" {
  local skill="$REPO_ROOT/skills/overnight-improve/SKILL.md"
  local preflight="$REPO_ROOT/skills/overnight-improve/references/preflight-checklist.md"
  run grep -F 'git worktree add -b "$BRANCH" <worktree-path> origin/main' "$preflight"
  [ "$status" -eq 0 ]
  run grep -F 'git log --oneline main..HEAD' "$skill"
  [ "$status" -eq 1 ]
  run grep -Fc 'git log --oneline origin/main..HEAD' "$skill"
  [ "$output" -eq 3 ]
  local rollback
  rollback=$(awk -F '`' '/^- For rollback only/ {print $2}' "$skill")
  [ -n "$rollback" ]
  cd "$BATS_TEST_TMPDIR"
  git init -q --template=
  git config core.excludesFile /dev/null
  git config core.hooksPath /dev/null
  printf '/.pi/\n' > .gitignore
  git add .gitignore
  git -c user.name=Test -c user.email=test@example.test commit -qm baseline --no-gpg-sign
  mkdir .pi
  echo state > .pi/overnight-run-state.md
  echo config > .pi/overnight-config.yaml
  : > .gitignore
  git -c user.name=Test -c user.email=test@example.test commit -qam 'change ignore rules' --no-gpg-sign
  echo stray > .pi/generated
  touch overnight-run-state.md
  run bash -c "$rollback"
  [ "$status" -eq 0 ]
  [ "$(<.pi/overnight-run-state.md)" = state ]
  [ "$(<.pi/overnight-config.yaml)" = config ]
  [ ! -e .pi/generated ]
  [ ! -e overnight-run-state.md ]
}

@test "overnight uses one captured branch and keeps retry history independent of line and title" {
  run python3 - "$REPO_ROOT/skills/overnight-improve/SKILL.md" <<'PY'
from pathlib import Path
import sys
text = Path(sys.argv[1]).read_text()
setup, template = text.split("## Loop prompt template", 1)
assert "`{{run_branch}}` → actual overnight branch from `git branch --show-current`" in setup
branch = "overnight-example-2026-01-01"
rendered = template.replace("{{run_branch}}", branch)
assert f"working on branch `{branch}`" in rendered
assert f"branch: {branch}" in rendered
assert "<today>" not in rendered
assert "Match by path, category, stable symbol or short evidence anchor, and the specific defect." in template
assert "Use line and title for display only" in template
assert "On a retry, update the same entry and retain the prior failed attempt" in template
PY
  [ "$status" -eq 0 ]
}

@test "overnight wrap-up keeps bounded GitHub review and gates follow-up fixes" {
  local skill="$REPO_ROOT/skills/overnight-improve/SKILL.md"
  local schema="$REPO_ROOT/skills/overnight-improve/references/config-schema.md"
  run python3 - "$skill" "$schema" <<'PY'
from pathlib import Path
import sys
text, schema = (Path(path).read_text() for path in sys.argv[1:])
wrap = text.split("W4. ", 1)[1].split("W5. ", 1)[0]
for clause in ("CodeRabbit GitHub app", "max_wrap_iterations", "review bodies and threads on GitHub",
               "wait up to 15 minutes", "independent review fallback once",
               "Re-run all gates", "do NOT push a broken commit"):
    assert clause in wrap, clause
assert "max PR review follow-up rounds" in text and "max PR review follow-up rounds" in schema
PY
  [ "$status" -eq 0 ]
}

@test "package guidance no longer invokes the Amp permissions command" {
  run grep -rnE '/permissions(`|[[:space:]])' "$REPO_ROOT/prompts" "$REPO_ROOT/skills" "$REPO_ROOT/references"
  [ "$status" -eq 1 ]
}
