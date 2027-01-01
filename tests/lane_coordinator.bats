#!/usr/bin/env bats

load test_helper

setup() {
  setup_package_test
  PACKAGE_DIR="$REPO_ROOT"
  SKILL_DIR="$PACKAGE_DIR/skills/lane-coordinator"
}

@test "shared workflow projection retains nested rules and scoped review commands" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import re
import sys

skill = Path(sys.argv[1])
text = (skill / "references/lane-rules.md").read_text()
match = re.search(r"^## Shared workflow\n(.*?)(?=^#{1,2} |\Z)", text, re.M | re.S)
assert match, "Missing shared workflow section"
workflow = match.group(1)
for title in ("Design, then plan", "Worktrees and pull requests", "Scope and evidence",
              "Private information and writing"):
    assert f"### {title}\n" in workflow, f"Rules escaped shared section: {title}"
for phrase in ("/second-opinion`", "/second-opinion --with-spec", "repo's PR review bot",
               "No pre-PR independent review", "special risk",
               "No timeout increases as a fix", "Never edit another lane's worktree",
               "By default, wait for the previous PR to merge", "The project overlay may allow stacking",
               "No secrets in files"):
    assert phrase in workflow, phrase
assert "equivalent review" not in workflow
assert "run `/adversarial-review`" not in workflow
conflict_rule = "If instructions conflict, stop and ask the coordinator."
assert conflict_rule in " ".join(workflow.split()), "Projection omits conflict stop rule"
effort = text.split("## Rules for every lane\n", 1)[1].split("\n## Sequencing", 1)[0]
assert conflict_rule in " ".join(effort.split()), "Effort rules omit conflict stop rule"
for name in ("SKILL.md", "references/lane-template.md"):
    assert "lanes/COMMON-RULES.md" in (skill / name).read_text(), name
PY
  [ "$status" -eq 0 ]
}

@test "lane rules fold the approved check and bot-review defaults" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys
skill = Path(sys.argv[1])
common = " ".join((skill / "references/lane-rules.md").read_text().split())
for phrase in (
    "tests for the modules you changed", "repo's type check, lint and `git diff --check`",
    "CI green at the PR head", "repo's PR review bot", "No pre-PR independent review",
    "unless the bot is unavailable at the head", "reason recorded", "special risk",
    "red required check is `blocked`", "Candidate learnings", "up to 5 one-line",
    "source URL", "or `none`", "as plain text in your final message"):
    assert phrase in common, phrase
assert "#independent-review-fallback" in common
assert "local CodeRabbit" not in common
coordinator = (skill.parent / "pr-closeout/references/coordinator-check.md").read_text()
assert "../SKILL.md#independent-review-fallback" in coordinator
assert "Missing mandatory PR review still blocks" in " ".join(coordinator.split())
PY
  [ "$status" -eq 0 ]
}

@test "coordinator records accepted review candidates in the private store" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys
skill = Path(sys.argv[1])
main = " ".join((skill / "SKILL.md").read_text().split())
base = " ".join((skill / "references/base-rules.md").read_text().split())
template = " ".join((skill / "references/lane-template.md").read_text().split())
contract = " ".join((skill.parent / "pr-closeout/references/project-review-contract.md").read_text().split())
for phrase in ("Candidate learnings", "commit and push the private store", "note the update in STATE"):
    assert phrase in main, phrase
assert "withdraw stale held instructions before cleanup" in base
assert "Candidate learnings" in template and "source URL" in template
assert template.index("**Notes for later**") < template.index("**Candidate learnings**")
assert main.index("**Notes for later**") < main.index("Lanes end with **Candidate learnings**")
for phrase in ("For a lane prompt that selects bot-led PR review", "current-head bot round"):
    assert phrase in contract, phrase
assert "Only the coordinator writes private profiles" in contract
PY
  [ "$status" -eq 0 ]
}

@test "lane checkpoints reread changed prompts and distinguish evidence from inference" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
workflow = ' '.join((skill / 'references/lane-rules.md').read_text().split())
for phrase in ('starting SHA256', 'each irreversible or outward step', 'push, PR opening',
               'setup/config mutation and final ready report', 'if changed', 'reread and reconcile', 'lane instruct'):
    assert phrase in workflow, phrase
# The lane template points at the shared checkpoints instead of restating them.
lane = ' '.join((skill / 'references/lane-template.md').read_text().split())
assert "shared workflow's prompt-hash checkpoints" in lane
assert 'starting SHA256' not in lane
coordinator = ' '.join((skill / 'SKILL.md').read_text().split())
for text in (workflow, coordinator):
    for phrase in ('observed', 'command or source', 'inferred'):
        assert phrase in text, phrase
assert 'uniqueness or identity assumption stays inferred until tested by a lane' in coordinator
# Amendment delivery lives in the common-rules header; the disk routine in morning.md.
header = ' '.join((skill / 'references/lane-rules.md').read_text().split('## Shared workflow', 1)[0].split())
for phrase in ('dated heading', 'prompt copy is observable', 'checkpoint is loaded',
               'explicit reread instruction', 'Mark delivery unknown until confirmed',
               'never rerun a start to deliver an amendment'):
    assert phrase in header, phrase
morning = ' '.join((skill / 'references/morning.md').read_text().split())
for phrase in ('shared-resource lead', 'exact cleanup list', 'never cleans up another project',
               'Needs the human'):
    assert phrase in morning, phrase
closeout = (skill.parent / 'pr-closeout/SKILL.md').read_text()
assert 'lane prompt checkpoint' in closeout
PY
  [ "$status" -eq 0 ]
}

@test "skill points at the bundled coordinator instead of describing lane commands" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import re
import sys

skill = Path(sys.argv[1])
raw = (skill / 'SKILL.md').read_text()
coordinator = ' '.join(raw.split())
pointer = ' '.join(raw.split('## Where things live\n', 1)[1].split('\n## ', 1)[0].split())
for phrase in ('`Worker: lane`', 'coordinator bundled with `lane`', '`lane init` prints its path',
               'report lifecycle, closure and archive order', 'ours adds habits but no authority'):
    assert phrase in pointer, phrase
assert '**every user message**' in coordinator
attention = ' '.join(raw.split('## Every turn\n', 1)[1].split('\n## ', 1)[0].split())
for phrase in ('bundled skill describes', 'Instructions and human gates travel through `lane`',
               "the owner can also answer in the lane's pane", 'No separate notes or messaging channel'):
    assert phrase in attention, phrase
# The trimmed skill stays focused on habits; mechanics belong to the bundled coordinator.
assert len(raw.splitlines()) <= 180, 'The skill holds habits; mechanics belong to the bundled coordinator'
# Allow canonical report reads and the two covered-answer paths, not a second mechanics guide.
commands = re.compile(r'`lane (?:--host \S+ )?(?:start|status|instruct|answer|report|retire|cleanup|launch-status|inbox)\b[^`]*`')
report_readers = {'SKILL.md', 'references/coordination-template.md'}
for name in ('SKILL.md', 'references/harness-notes.md',
             'references/coordination-template.md', 'references/covered-answers.md'):
    hits = commands.findall((skill / name).read_text())
    if name in report_readers:
        assert hits == ['`lane report <task>`'], (name, hits)
    else:
        assert len(hits) <= (2 if name == 'references/covered-answers.md' else 0), (name, hits)
for word in ('launch-status', '--creation-id', '--expected-hash', 'herdr-lane', 'send.py', 'reports/inbox/'):
    assert word not in coordinator, word
PY
  [ "$status" -eq 0 ]
}

@test "legacy Herdr stack is absent and finished lanes use one report" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
refs = skill / 'references'
removed = (
    refs / 'legacy-herdr.md', refs / 'closed-template.md',
    skill / 'scripts/launch.py', skill / 'scripts/send.py', skill / 'scripts/messages.py',
)
for path in removed:
    assert not path.exists(), path
texts = [(path, path.read_text()) for path in [skill / 'SKILL.md', *refs.glob('*.md')]]
for path, text in texts:
    assert 'legacy-herdr.md' not in text, path
    assert 'scripts/launch.py' not in text, path
    assert 'scripts/send.py' not in text, path
    assert 'scripts/messages.py' not in text, path
    assert 'herdr-lane' not in text, path
assert 'STATE-archive.md' in (refs / 'state-template.md').read_text()
assert 'CLOSED-<month>.md' not in (refs / 'state-template.md').read_text()
lane = (refs / 'lane-template.md').read_text()
assert 'One report' in lane or 'one report' in lane
assert 'paused lane' in lane
assert 'Before closing or a long pause' not in lane
assert 'report and handoff' not in (skill / 'SKILL.md').read_text()
assert 'STATE-archive.md' in (skill / 'scripts/morning.py').read_text()
assert 'CLOSED-*.md' in (refs / 'morning.md').read_text()
assert 'herdr workspace report-metadata' not in (refs / 'claude-lane-settings.json').read_text()
assert "otherwise blank/`herdr`" not in (refs / 'coordination-template.md').read_text()
assert 'Remove the handoff' in (refs / 'handoff-template.md').read_text()
assert 'codex -s workspace-write' not in (refs / 'harness-notes.md').read_text()
assert 'held instructions are delivered' in (refs / 'lane-rules.md').read_text()
PY
  [ "$status" -eq 0 ] || {
    echo "$output"
    false
  }
}

@test "partner checks tie work to outcomes and hook into existing steps" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
refs = skill / "references"
read = lambda path: " ".join(path.read_text().split())
raw = (skill / "SKILL.md").read_text()
main = " ".join(raw.split())
partner = " ".join(raw.split("## Partner checks\n", 1)[1].split("\n## ", 1)[0].split())
for check in ("**Tie work to the goal.**", "**Step back at set points.**", "**Rehearsal first.**",
              "**Check before telling.**", "**Read back decisions first.**"):
    assert check in partner, check
# Off-goal work stops for the human rather than getting a one-line note.
assert "off-goal and **stop and ask**" in partner
for phrase in ("**3 merges in one area**", "overrides it in one word", "log the override",
               "`tried: <how>` or `guess`", "recorded environment limits", "`Decisions in force: D3, D7`",
               "Re-test machine or tool facts", "that drive a recommendation that turn"):
    assert phrase in partner, phrase
for phrase in ("Only a try moves an outcome", "after closure before a try",
               "The human confirms proposed rows and status changes",
               "If a row's wording or status is in question, ask", "mark stale outcome rows by hand",
               "status remains `untried`", "pending try, owner and next try date"):
    assert phrase in main, phrase
state = read(refs / "state-template.md")
for phrase in ("## Outcomes (required, 3–7 rows)", "works / partly / doesn't / untried",
               "A merge never sets `works`", "last try is over 7 days old", "`rehearsal`", "D1 ("):
    assert phrase in state, phrase
lane = (refs / "lane-template.md").read_text()
assert lane.splitlines()[1].startswith("<O<n>:") and "Maintenance:" in lane.splitlines()[1]
for phrase in ("Outcome: <who> can <do what> on <which setup>.", "Tried by:",
               "Maintenance (no user outcome): one green PR.", "`not tried (why)`", "**Notes for later**"):
    assert phrase in lane, phrase
assert "## Recorded environment limits\n" in (refs / "coordination-template.md").read_text()
PY
  [ "$status" -eq 0 ] || {
    echo "$output"
    false
  }
}

@test "report reply leads with one verified owner ask or the outcome or coordinator's next step" {
  run python3 - "$SKILL_DIR/SKILL.md" <<'PY'
from pathlib import Path
import sys

text = Path(sys.argv[1]).read_text()
reports = text.split("## Handling a report\n", 1)[1].split("\n## ", 1)[0]
reply = " ".join(reports.split("**Reply.**", 1)[1].split("\n4.", 1)[0].split())
for phrase in ("one verified action or decision, who owns it and where to take it",
               "outcome or the coordinator's next step, with no owner ask",
               "re-observed now", "keep any choice keys", "one batched instruction"):
    assert phrase in reply, phrase
PY
  [ "$status" -eq 0 ]
}

@test "human attention push is once per state change and harness scoped" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
reports = ' '.join((skill / 'SKILL.md').read_text().split('## Handling a report\n', 1)[1].split('\n## ', 1)[0].split())
for phrase in ('once per lane state change', 'record it in STATE', 'harness-notes.md'):
    assert phrase in reports, phrase
# The harness notes keep the push tool's limits: presence check, never an approval channel.
harness = (skill / 'references/harness-notes.md').read_text()
assert 'PushNotification' in harness and 'presence check' in harness
assert 'never an approval channel' in harness
assert 'No equivalent callable push tool' in harness
PY
  [ "$status" -eq 0 ]
}

@test "lane guidance checks real outcomes and resolves project Git policy" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
coordinator = " ".join((skill / "SKILL.md").read_text().split())
lane = " ".join((skill / "references/lane-template.md").read_text().split())
closeout = " ".join((skill.parent / "pr-closeout/SKILL.md").read_text().split())
check = (skill.parent / "pr-closeout/references/coordinator-check.md").read_text()
fit, _, _ = check.partition("## Verify before calling ready")
assert "../../../references/review-framing.md" in fit
for text in (fit, lane):
    for phrase in ("infrastructure-only", "unverified"):
        assert phrase in text, phrase
for phrase in ("human's current workflow", "what the change gives the human",
               "why existing mechanisms do not already cover it"):
    assert phrase in lane, phrase
common = " ".join((skill / "references/lane-rules.md").read_text().split())
for text in (lane, common, check):
    lead = [text.index(f'`{field}:') for field in ('Result', 'Next', 'Not verified')]
    assert lead == sorted(lead)
    assert '`# Details`' in text
assert 'summary of at most ten' not in lane
assert 'Try result first' not in coordinator
for text in (coordinator, lane, closeout, common):
    for phrase in ("COORDINATION.md", "repo rules", "ask on conflict", "method", "authority"):
        assert phrase in text, phrase
assert "Merge the base, resolve" not in closeout
assert "required adversarial readiness evidence" not in coordinator
assert "`/adversarial-review` before a PR" not in lane
assert "special risk" in lane
PY
  [ "$status" -eq 0 ]
}

@test "coordinator carries remote evidence lessons and queue-aware overlap guidance" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
coordinator = " ".join((skill / "SKILL.md").read_text().split())
common = " ".join((skill / "references/lane-rules.md").read_text().split())
closeout = " ".join((skill.parent / "pr-closeout/SKILL.md").read_text().split())
check = " ".join((skill.parent / "pr-closeout/references/coordinator-check.md").read_text().split())

for phrase in ("attach the issue text as a named input", "saved host/worker enrollment",
               "start approved independent pieces that fit the lane limit"):
    assert phrase in coordinator, phrase
for phrase in ("uniqueness or identity assumption", "tested by a lane"):
    assert phrase in coordinator, phrase
for phrase in ("recorded environment limits", "recorded facts"):
    assert phrase in coordinator, phrase
for phrase in ("decisions in force", "explicit `no X`"):
    assert phrase in coordinator, phrase

for text in (check, common, closeout):
    for phrase in ("merge queue", "combined head", "queue-ready"):
        assert phrase in text, (phrase, text[:80])
assert "detect or record merge-queue status" in common
assert "only for a real conflict" in common
assert "do not assume it" in common
assert "local HEAD = remote PR head = tested revision = CI revision" in check
assert "without a merge queue" in closeout
PY
  [ "$status" -eq 0 ]
}

@test "closeout shares one cross-family report-only attack review with polish" {
  run python3 - "$PACKAGE_DIR/skills" <<'PY'
from pathlib import Path
import re
import sys

skills = Path(sys.argv[1])
contract = skills / "pr-closeout/references/project-review-contract.md"
phase = contract.read_text().split("### One review phase\n", 1)[1].split("\n### ", 1)[0]
phase = " ".join(phase.split())
for phrase in ("one fresh whole-change reviewer", "configured model", "different family from the author's",
               "verify the resolved model", "both identities/families", "incomplete independence",
               "report-only", "falsify claims", "unneeded code", "reproductions",
               "complete file:line arguments", "attempted/disproved attacks",
               "not its two-reviewer dispatch", "no automatic fan-out",
               "evidence of this method/independence"):
    assert phrase in phase, phrase
mandate = re.search(r"\[Reviewer mandate\]\(([^)#]+)#reviewer-mandate\)", phase)
assert mandate, "Missing section-only mandate link"
assert "## Reviewer mandate\n" in (contract.parent / mandate.group(1)).read_text()
polish = (skills / "polish-core/SKILL.md").read_text()
dispatch = polish.split("### 3i: Dispatch Subagents\n", 1)[1].split("\nThe reviewer receives:", 1)[0]
assert "one fresh whole-change reviewer" in dispatch
assert "project-review-contract.md#one-review-phase" in dispatch
assert "report-only even in fix mode" in dispatch
assert "contract's linked Reviewer mandate" in polish
assert "Independent review: author <model/family>; reviewer <resolved model/family>; attacks <ledger/evidence>" in polish
report = polish.split("## Phase 5: Report\n", 1)[1].split("\n### ", 1)[0]
assert "Recompute final content identity after Phase 4" in report
assert "review affected scope under the shared contract or mark independent coverage incomplete" in report
assert "only the parent's own eligible findings are auto-fixes" in polish
assert "derive initial invariants from code before reading author reports or prior reviews" in polish
assert "subagent_type:" not in dispatch, "Roles must be chosen by configured/resolved family"
assert "Reviewer mandate" not in dispatch, "Keep the mandate summary in the contract"
closeout = (skills / "pr-closeout/SKILL.md").read_text()
assert "do not add a pre-PR or second local review" in closeout
PY
  [ "$status" -eq 0 ]
}

@test "coordinator checks bundled skills without replacing required lane tools" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
text = " ".join((skill / "SKILL.md").read_text().split())
for phrase in ("Required siblings", "beside them", "if one is missing, stop"):
    assert phrase in text, phrase
for name in ("pr-closeout", "polish-core", "second-opinion-core", "adversarial-review"):
    assert name in text and (skill.parent / name / "SKILL.md").is_file(), name
template = (skill / "references/lane-template.md").read_text()
assert "<resolved harness-notes path>" in template
# lane-rules.md is sent as-is, so it names package-relative paths, not placeholders.
rules = (skill / "references/lane-rules.md").read_text()
assert "<resolved" not in rules and "references/harness-notes.md" in rules and "Finding the package" in rules
PY
  [ "$status" -eq 0 ]
}

@test "lane Git fallback depends on absent policy rather than absent rule files" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

refs = Path(sys.argv[1]) / "references"
lane = (refs / "lane-template.md").read_text()
common = (refs / "lane-rules.md").read_text()
assert "If none exist:" not in lane
# One home: the shared workflow carries the fallback; the lane template points to it.
assert "Git policy exists" not in lane and "no-policy Git fallback" in lane
fallback = " ".join(common.split("Without project or repo Git policy,", 1)[1].split())
for phrase in ("resolve conflicts by merging the base branch into yours",
               "never push to a default branch or merge a PR",
               "never rewrite someone else's branch"):
    assert phrase in fallback, phrase
PY
  [ "$status" -eq 0 ]
}

@test "lane coordinator is discoverable through the validated Pi package inventory" {
  run bash "$REPO_ROOT/scripts/validate" --verbose
  [ "$status" -eq 0 ]
  [[ "$output" == *"OK:    lane-coordinator/SKILL.md"* ]]
}

@test "lane coordinator bundled Markdown references resolve inside its package" {
  run python3 - "$SKILL_DIR" "$PACKAGE_DIR" <<'PY'
from pathlib import Path
import re
import sys

skill = Path(sys.argv[1]).resolve()
root = Path(sys.argv[2]).resolve()
entry = skill / "SKILL.md"
assert entry.is_file(), f"Missing skill entry: {entry}"
visited = set()
people = skill / "references/people-template.md"
assert people.is_file(), "Missing people bootstrap template"
pending = [entry, root / "skills/pr-closeout/SKILL.md", root / "skills/polish-core/SKILL.md", root / "prompts/review-prs.md"]
while pending:
    source = pending.pop()
    if source in visited:
        continue
    visited.add(source)
    for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", source.read_text()):
        if "://" in target or target.startswith("#"):
            continue
        resolved = (source.parent / target.split("#", 1)[0]).resolve()
        assert root in resolved.parents, f"Reference escapes skill: {source}: {target}"
        assert resolved.is_file(), f"Broken reference: {source}: {target}"
        if resolved.suffix == ".md":
            pending.append(resolved)
assert people in visited, "People bootstrap template is not reachable through bundled links"
assert len(visited) > 1, "No bundled references reachable from the skill entry"
print(f"Resolved {len(visited)} bundled Markdown files")
PY
  [ "$status" -eq 0 ]
}

@test "coordinator routines expose catch-up rules and project-owned commands" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
text = (skill / "SKILL.md").read_text()
routines = text.split("## Routines\n", 1)[1].split("\n## ", 1)[0]
start = routines.split("**Coordinate:**", 1)[1].split("**End of day:**", 1)[0]
for phrase in ("coordinate <project>", "end of day <project>", "weekly <project>"):
    assert phrase in text.split("\n---", 1)[0], phrase
    assert phrase in routines, phrase
for phrase in ("only one project folder", "Routines", "**unknown**", "grant no authority"):
    assert phrase in " ".join(routines.split()), phrase
for phrase in ("18 hours", "last STATE commit", "7 days", "missing", "stale outcome rows by hand"):
    assert phrase in " ".join(start.split()), phrase
assert start.index("pick-up test") < start.index("drift report") < start.index("morning") < start.index("status reply")
assert "don't run it unasked" in " ".join(start.split())
morning = (skill / "references/morning.md").read_text()
assert "--json state,headRefOid,statusCheckRollup" in morning
assert "## Disk routine (end of day and weekly)\n" in morning, "Missing disk routine"
disk = " ".join(morning.split("## Disk routine (end of day and weekly)\n", 1)[1].split("\n## ", 1)[0].split())
for phrase in ("five largest lane folders with sizes", "private reports only", "free-space threshold",
               "**Needs the human**", "unknown, not healthy", "never infer deletion approval from a disk warning",
               "If no disk-check command exists", "inspect only configured roots manually",
               "observation time", "missing commands, roots or measurements unknown",
               "Cleanup follows STATE's exact-list approval rules"):
    assert phrase in disk, phrase
eod = " ".join(routines.split("**End of day:**", 1)[1].split("**Weekly:**", 1)[0].split())
assert "disk check" in eod and "step-back paragraph" in eod
weekly = " ".join(routines.split("**Weekly:**", 1)[1].split()[:60])
for phrase in ("disk check", "rule-file budgets", "parked lanes without stop/resume lines"):
    assert phrase in weekly, phrase
coordination = (skill / "references/coordination-template.md").read_text()
for phrase in ("## Routines", "Drift check", "Morning sweep", "Budget", "report",
               "Disk check (end of day + weekly)", "minimum free GiB", "explicit roots"):
    assert phrase in coordination, phrase
for stamp in ("Last end of day: <date time>", "Last weekly pass: <date>"):
    assert stamp in routines and stamp in (skill / "references/state-template.md").read_text(), stamp
PY
  [ "$status" -eq 0 ]
}

@test "lane reports and handoffs declare bulky output disposal conditions" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
for name, anchor in (("handoff-template.md", "- Bulky outputs:"),
                     ("lane-template.md", "List bulky outputs:")):
    text = (skill / "references" / name).read_text()
    declaration = next((line for line in text.splitlines() if line.startswith(anchor)), "")
    assert declaration, f"Missing bulky output declaration: {name}"
    for phrase in ("path", "size", "safe to delete when", "none", "unknown"):
        assert phrase in declaration, (name, phrase)
PY
  [ "$status" -eq 0 ]
}

@test "handoffs are only for paused lanes and share the report location" {
  grep -Fq "paused lane must be resumed by another" "$SKILL_DIR/references/lane-template.md"
  grep -Fq 'reports/<lane-id>-HANDOFF.md' "$SKILL_DIR/references/lane-template.md"
  grep -Fq 'finished or blocked lane writes no handoff' "$SKILL_DIR/references/lane-template.md"
  grep -Fq 'Report and handoff mechanics come' "$SKILL_DIR/SKILL.md"
}

@test "routine prompt wrappers select the named routine with unchanged project arguments" {
  local name routine
  for name in eod weekly; do
    routine="weekly"
    [ "$name" != eod ] || routine="end of day"
    run grep -F "\"$routine\"" "$PACKAGE_DIR/prompts/$name.md"
    [ "$status" -eq 0 ]
    grep -Fq 'lane-coordinator' "$PACKAGE_DIR/prompts/$name.md"
    grep -Fq '$ARGUMENTS' "$PACKAGE_DIR/prompts/$name.md"
    jq -e --arg path "./prompts/$name.md" '.pi.prompts | index($path) != null' "$PACKAGE_DIR/package.json"
  done
}

@test "lane guidance scopes review loading, size defaults and live authority" {
  run python3 - "$SKILL_DIR" "$PACKAGE_DIR" <<'PY'
from pathlib import Path
import sys

skill, package = map(Path, sys.argv[1:])
lane = (skill / "references/lane-template.md").read_text()
closeout = (package / "skills/pr-closeout/SKILL.md").read_text()
# Review loading and size defaults have one home in pr-closeout; the lane template points there.
assert "Read only [Review evidence]" in closeout and "Only the coordinator writes profiles" in closeout
assert "`pr-closeout`" in lane and "bounded bot opportunity" in lane
for phrase in ("~1k hand-written product lines", "~1.5× product", "~1k changed lines in total",
               "COORDINATION.md", "otherwise treat", "project's own rule wins"):
    assert phrase in closeout, phrase
    assert phrase == "COORDINATION.md" or phrase not in lane, phrase
assert "~1.5k" not in closeout
live = (skill / "references/live-changes.md").read_text()
for phrase in ("project's authority table", "approved plan with a cost cap", "lane's own resources",
               "propose the exact commands and wait", "Use short-lived tokens.",
               "only where the project's rules permit it", "Never print, log or pass secrets as arguments."):
    assert phrase in live, phrase
PY
  [ "$status" -eq 0 ]
}

@test "coordinator checks live state and phase readiness before action" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
text = (skill / "SKILL.md").read_text()
prompt = " ".join(text.split("## Partner checks\n", 1)[1].split("\n## Start only", 1)[0].split())
for phrase in ("Before advising action",
               "refresh the live PR/head/CI and session state it relies on",
               "an open lane is not a running session",
               "Reuse an existing lane, PR, issue or tool", "numbering the next lane"):
    assert phrase in prompt, phrase
# A merge moves no outcome; merges are counted per area and the check lists what a PR unblocks.
flat = " ".join(text.split())
assert "Only a try moves an outcome" in flat
assert "**3 merges in one area**" in flat
check = " ".join((skill.parent / "pr-closeout/references/coordinator-check.md").read_text().split())
assert "every lane the PR unblocks or conflicts with" in check
state = " ".join((skill / "references/state-template.md").read_text().split())
for phrase in ("respecting each decision's scope", "do not make route-specific dependencies global"):
    assert phrase in state, phrase
PY
  [ "$status" -eq 0 ]
}

@test "coordinator templates retain scoped conditions and authority" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
texts = {name: " ".join((skill / name).read_text().split()) for name in
         ("SKILL.md", "references/state-template.md", "references/handoff-template.md", "references/lane-template.md")}
condition = "all current resume conditions and who decides (a person, or none if automatic)"
for name, text in texts.items():
    if name != "SKILL.md":
        assert condition in text, name
assert "stop/resume lines for overnight lanes" in texts["SKILL.md"]
assert "Decisions in force carry IDs (`D1`…)" in texts["SKILL.md"]
for phrase in ("name each decision's scope", "respecting each decision's scope",
               "do not make route-specific dependencies global"):
    assert phrase in texts["references/state-template.md"], phrase
for phrase in ("- Delivered inputs:", "delivery does not grant authority to run",
               "execution authority's scope/source or approval still needed"):
    assert phrase in texts["references/handoff-template.md"], phrase
PY
  [ "$status" -eq 0 ]
}

@test "STATE stays small at write time and daily maintenance enforces its budget" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
state = (skill / "references/state-template.md").read_text()
for phrase in ("one home per fact", "one-word state", "PR numbers without heads or CI",
               "next actor and action", "report path", "## Needs the human", "ordered one-liners",
               "## Waiting on others", "not already a lane row's next actor", "at most about 10",
               "not already in the project's rule files", "dated or triggered items", "not already in a lane row",
               "Parked: <links to paused lane rows", "all current resume conditions and who decides"):
    assert phrase in " ".join(state.split()), phrase
text = (skill / "SKILL.md").read_text()
# Write-time steps live in the template's header; the skill keeps the rule and the pick-up test.
updates = " ".join(state.split("<!-- Writing it:", 1)[1].split("-->", 1)[0].split())
decisions = " ".join(state.split("## Decisions in force\n", 1)[1].split("\n## ", 1)[0].split())
for phrase in ("Keep only open task rows", "bundled coordinator's", "STATE-archive.md", "archive",
               "Replace, don't add", "one home", "Task closure does not accept an outcome",
               "word budget", "1,600 words", "read-only legacy history", "never new destinations",
               "A decision still in force never moves to the archive", "staging named files only",
               "`coordinator.py now`"):
    assert phrase in updates, phrase
for phrase in ("25 words", "full record", "Done or superseded", "rule files", "move to the archive",
               "ask the human which to retire", "D1 ("):
    assert phrase in decisions, phrase
for phrase in ("exact deletion list with sizes", "require approval of that list before deletion",
               "Unknown safety or size is not deletion-ready", "refuse to overwrite a file changed since"):
    assert phrase in updates, phrase
flat = " ".join(text.split())
assert "**Replace, don't add**" in flat and "each outcome's status and the human's next decision" in flat
assert "200 lines" not in flat, "STATE budgets are in words"
for phrase in ("bundled skill's task closure and archive procedure", "closure as outcome acceptance",
               "within its word budget", "every decision still in force"):
    assert phrase in flat, phrase
eod = " ".join(text.split("**End of day:**", 1)[1].split("**Weekly:**", 1)[0].split())
for phrase in ("drift check", "budget", "step-back paragraph", "tomorrow's first actions",
               "Last end of day", "`Budgets`", "bundled closure procedure"):
    assert phrase in eod, phrase
weekly = " ".join(text.split("**Weekly:**", 1)[1].split("**Human away", 1)[0].split())
for phrase in ("re-try each outcome row", "duplicate", "superseded", "intent check",
               "at most 3 notes", "reports/BACKLOG-NOTES.md", "reports/SKILL-FRICTION.md"):
    assert phrase in weekly, phrase
assert "Full record: `reports/decision.md`." in state
PY
  [ "$status" -eq 0 ]
}

@test "lane report size filter counts every addition in exactly one bucket" {
  run python3 - "$SKILL_DIR" <<'PY'
import json
from pathlib import Path
import re
import subprocess
import sys

text = (Path(sys.argv[1]).parent / "pr-closeout/references/coordinator-check.md").read_text()
filters = re.findall(r"--json files --jq '([^']+)'", text)
assert len(filters) == 1, filters
# Each kind's additions are distinct bits, so a miscounted path changes the exact total.
tests = ["tests/lane_coordinator.bats", "tests/python/pr_snapshot_stable.json", "test/run.sh",
         "pkg/tests/run.py", "pkg/test/run.py", "src/app_test.go", "src/app.spec.ts", "pkg/test_run.py"]
docs = ["README.md", "docs/guide.md", "tests/README.md"]
product = ["bin/dot-install", "latests/run.sh", "src/tests.py", "libexec/testsuite/run.sh", "src/latest_results.py"]
generated = ["package-lock.json", "web/Cargo.lock", "vendor/lib/a.go", "go.sum", "tests/vendor/README.md"]
paths = tests + docs + product + generated
files = [{"path": path, "additions": 1 << bit} for bit, path in enumerate(paths)]
def total(group):
    return sum(item["additions"] for item in files if item["path"] in group)
result = subprocess.run(["jq", "-c", filters[0]], input=json.dumps({"files": files}),
                        capture_output=True, text=True, check=True)
counts = json.loads(result.stdout)
assert counts == {"tests": total(tests), "docs": total(docs),
                  "generated": total(generated), "product": total(product)}, counts
assert sum(counts.values()) == sum(item["additions"] for item in files), counts
PY
  [ "$status" -eq 0 ] || {
    echo "$output"
    false
  }
}

@test "coordinator delegates bot waiting and requires snapshot consistency" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys
skill = Path(sys.argv[1])
assert "../pr-closeout/references/coordinator-check.md" in (skill / "SKILL.md").read_text()
text = " ".join((skill.parent / "pr-closeout/references/coordinator-check.md").read_text().split())
assert "../SKILL.md#bounded-waiting" in text
assert "../SKILL.md#snapshot-helper" in text
assert "unreadable final PR observation, refresh before recommending ready" in text
assert "do not make the human relay or babysit that wait" in text
assert "--repo <lane worktree> --github-repo <repo> --pr <n>" in text
assert "ignore only its local blockers" in text
PY
  [ "$status" -eq 0 ]
}

@test "lane contract and harness notes carry the bot opportunity" {
  run python3 - "$SKILL_DIR/references" <<'PY'
from pathlib import Path
import sys
references = Path(sys.argv[1])
def read(name):
    return " ".join((references / name).read_text().split())
lane = read("lane-template.md")
assert "Complete closeout's bounded bot opportunity" in lane
assert "bot-opportunity evidence" in lane
assert "bounded bot opportunity and final thread and review-body read" in read("lane-rules.md")
harness = read("harness-notes.md")
assert "Wait for the bot-review budget" in harness
assert "remaining budget as the stop/resume line" in harness
PY
  [ "$status" -eq 0 ]
}

@test "pr text is registered and discoverable with a bounded skill entry" {
  run python3 - "$PACKAGE_DIR" "$REPO_ROOT" <<'PY'
import json
from pathlib import Path
import sys

package, repo = map(Path, sys.argv[1:])
entry = package / "skills/pr-text/SKILL.md"
assert entry.is_file(), "Missing pr-text skill"
text = entry.read_text()
assert text.startswith("---\nname: pr-text\ndescription: Use when ")
assert len(text.splitlines()) < 150, "Keep the skill below 150 lines"
assert "./skills/pr-text/SKILL.md" in json.loads((package / "package.json").read_text())["pi"]["skills"]
for inventory in (repo / "AGENTS.md", package / "README.md"):
    assert "`pr-text`" in inventory.read_text(), str(inventory)
PY
  [ "$status" -eq 0 ] || {
    echo "$output"
    false
  }
  run bash "$REPO_ROOT/scripts/validate" --verbose
  [ "$status" -eq 0 ]
  [[ "$output" == *"OK:    pr-text/SKILL.md"* ]]
}

@test "writing consumers load pr text without weakening existing contracts" {
  run python3 - "$PACKAGE_DIR" <<'PY'
from pathlib import Path
import sys

package = Path(sys.argv[1])
closeout = (package / "skills/pr-closeout/SKILL.md").read_text()
references = package / "skills/lane-coordinator/references"
common = (references / "lane-rules.md").read_text()
writing = (references / "writing-rules.md").read_text()
text = (package / "skills/pr-text/SKILL.md").read_text()
assert "[pr-text](../pr-text/SKILL.md)" in closeout
assert "[pr-text](../../pr-text/SKILL.md)" in writing
# Projected common rules live outside the package: name the skill, not a relative link.
assert "Load the `pr-text` skill" in common
assert "PR bodies, review comments/replies and issues" in common
assert "pr-text/SKILL.md" not in common
assert "under ~10 lines" not in common
assert "## PR body shape" not in writing and "Verification:" not in writing
assert 'stacked on #N — review after it lands' in closeout
assert "stay draft until the parent merges" in closeout
assert "9. **P1 record before merge.**" in closeout
assert "posting permission is not permission to resolve" in closeout
for heading in ("## Publishing", "## Privacy", "## Chat and commit voice"):
    assert heading in writing, heading
assert "Changed text or destination needs a new OK" in writing
assert "Implementation approval" in writing
assert "Keep bot-generated blocks" in text
assert "Required disposition records" in text and "labels, hashes" in text
assert "grants no permission" in text
assert "DCO" in text and "AI disclosure" in text and "co-author" in text
assert "never open with" in text and "I added" in text
assert "Picking this up." in text and "Refs" in text and "Fixes" in text
assert "exact versions" in text and "Pin source links" in text
assert "three to six short paragraphs" in text
# Existing-PR replies can enter the loop without the new-PR body checklist.
loop = closeout.split("## Workflow\n", 1)[1]
assert "[pr-text](../pr-text/SKILL.md)" in loop.split("4. **CI failures.**", 1)[0]
harness = (references / "harness-notes.md").read_text()
bundled = harness.split("## Bundled", 1)[1].split("## Shell pitfalls", 1)[0]
assert "`pr-text`" in bundled
assert "PR titles" in text and "No emoji" in text and "shortest draft" in text
PY
  [ "$status" -eq 0 ] || {
    echo "$output"
    false
  }
}

@test "lane templates require an explicit host choice and remote binding or reason" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

refs = Path(sys.argv[1]) / "references"
lane = (refs / "lane-template.md").read_text()
host_lines = [line for line in lane.splitlines() if line.startswith("Host:")]
assert len(host_lines) == 1, "Lane template needs one explicit Host field"
assert host_lines[0].startswith("Host: <") and "reason" in host_lines[0], "Host field needs a choice and reason"
assert "(default)" not in host_lines[0], "Host field must not silently preselect local"
coordination = (refs / "coordination-template.md").read_text()
assert "## Hosts\n" in coordination, "Missing host bindings table"
assert "Project root" in coordination and "Worktree root" in coordination
assert "Use for" in coordination and "Binding or reason" in coordination
PY
  [ "$status" -eq 0 ] || {
    echo "$output"
    false
  }
}

@test "lane workers are the only host choice and retain shared habits" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import re
import sys

skill = Path(sys.argv[1])
refs = skill / "references"
read = lambda path: " ".join(path.read_text().split())
main, lane = read(skill / "SKILL.md"), read(refs / "lane-template.md")
coordination = read(refs / "coordination-template.md")
common = read(refs / "lane-rules.md")

for text in (main, lane):
    assert "`Worker: lane`" in text or "`Worker` is `lane`" in text
assert "installed bundled coordinator's `lane` start, recovery and input contract" in main
for phrase in ("3–4 running lanes", "next unblocked piece in **Plans in flight**",
               "if the human already approved the work and its launch",
               "Outside those plans, start only when asked",
               "New plans, merges, costs and live changes still need human approval",
               "saved host/worker enrollment", "Never send STATE, other lanes' context or credentials",
               "(references/base-rules.md#drafts-and-copies)", "(references/covered-answers.md)"):
    assert phrase in main, phrase
assert "| Worker |" in coordination and "Every worker is `lane`" in coordination
assert "no manual fallback" in lane
for name in ("launch.py", "send.py", "messages.py"):
    assert not (skill / "scripts" / name).exists(), name
for name in ("morning.py", "codex-review.sh", "claude-review.sh", "pi-review.sh"):
    assert (skill / "scripts" / name).is_file(), name
for phrase in ("`reports/<number>-evidence.json` next to its report", "with the file-write tool",
               '"prompt_sha256"', '"ci_head"', '"ready_claimed_at"', "`lanes/<number>-launch.json`",
               "not an approval", "re-observe an inferred claim", "keep it fixed for that claim",
               "An older `lane` ignores the file"):
    assert phrase in common, phrase
for phrase in ("writes the evidence file the shared workflow describes", "readiness checks",
               "**observed** (command or source) or **inferred**"):
    assert phrase in lane, phrase
assert "Read and check the report with `lane report <task>`; don't save a copy" in main
assert "bundled skill owns report lifecycle, readiness" in main
assert "tested head, CI revision, size, overlaps and merge order" in main
goals = re.findall(r"(?m)^#{1,2} Goal[ \t]*\r?\n(?:\r?\n)*([^\r\n]+)", (refs / "lane-template.md").read_text())
assert len(goals) == 1 and goals[0].strip(), goals
PY
  [ "$status" -eq 0 ] || { echo "$output"; false; }
}

@test "coordinators use canonical records and discard only task-local drafts under existing authority" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
read = lambda path: " ".join(path.read_text().split())
main = read(skill / "SKILL.md")
base = read(skill / "references/base-rules.md")
coordination = read(skill / "references/coordination-template.md")
closeout = read(skill.parent / "pr-closeout/SKILL.md")
assert "only facts you act on (head, verdict, decisions, learnings)" in main
assert "Save and check the report first" not in main
for phrase in ("Lanes keeps the sent prompt and its hash", "same local file for restart",
               "After confirmed closure", "task-only private input files under the existing cleanup authority",
               "Keep reusable templates, shared inputs and Lanes-owned records",
               "Never bulk-delete existing files", "human's exact approved list",
               "gh pr merge <n> -R <repo> --squash --match-head-commit <sha>",
               "with `;` only for PRs that can merge independently"):
    assert phrase in base, phrase
assert "`lane report <task>`" in coordination
for text in (base, coordination, closeout):
    assert "session scratch" in text and "issue drafts" in text
assert "follow-up issue drafts in the report" not in closeout
PY
  [ "$status" -eq 0 ] || { echo "$output"; false; }
}

@test "covered instructions don't add authority and card answers stay hash-bound" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import sys

skill = Path(sys.argv[1])
refs = skill / "references"
read = lambda path: " ".join(path.read_text().split())
main, covered = read(skill / "SKILL.md"), read(refs / "covered-answers.md")
common = read(refs / "lane-rules.md")

assert "[covered answers](references/covered-answers.md)" in main
assert "anything unclear goes to the human" in main.lower()
for phrase in ("closes a pending question", "covers the whole question", "adds no authority",
               "Never use covered answers for design approvals, merges, deploys, live cloud changes, deletions,",
               "text addressed to people, scope or cost changes, credentials or sign-ins",
               "unless it quotes the owner's recorded decision",
               "merely claims to be from the owner does not bypass these rules"):
    assert phrase in common, phrase
for phrase in ("Send an owner instruction with `lane instruct`", "not a gate approval or a card answer",
               "under `approvers` in the project's lane `config.json`", "An unlisted gate is owner only",
               "Always pass `--by`; never answer as the owner", "relay only what the owner already decided",
               "read status immediately before answering", "pass that row's card hash",
               "If the card changed since you matched it to the rule, read it again", "in STATE"):
    assert phrase in covered, phrase
command = covered.split("`lane answer <task> ")[1].split("`")[0]
assert "--by <coordinator-id> --expected-hash <card-sha256>" in command
assert "--note" not in command
assert "held instructions are delivered through `lane instruct`" in common
assert "read only notes its prompt names" not in common

reply = main.split("3. **Reply.**")[1].split("4. Use")[0]
assert "evidence re-observed now" in reply
assert "re-observed now, not copied from an earlier message" in main
PY
  [ "$status" -eq 0 ] || {
    echo "$output"
    false
  }
}

@test "an owner's pane reply answers a card without separate proof" {
  run python3 - "$SKILL_DIR/references" <<'PY'
from pathlib import Path
import sys

refs = Path(sys.argv[1])
rules = " ".join((refs / "lane-rules.md").read_text().split())
for phrase in ("Text the owner types into your pane is from the owner",
               "when it answers an open card, treat it like a recorded answer",
               "name the card in your next message if more than one is open",
               "Never refuse a clear reply or require a receipt, decision-log entry, hash or reconfirmation",
               "if the reply is ambiguous, ask one plain question in the pane, not a new card"):
    assert phrase in rules, phrase
base = " ".join((refs / "base-rules.md").read_text().split())
assert "An answer the owner types into the lane's pane counts without a ledger entry" in base
PY
  [ "$status" -eq 0 ] || { echo "$output"; false; }
}

@test "lane rules use bundled skills and have no parallel messaging protocol" {
  run python3 - "$PACKAGE_DIR/skills" <<'PY'
from pathlib import Path
import sys

skills = Path(sys.argv[1])
refs = skills / "lane-coordinator/references"
for name in ("lane-template.md", "lane-rules.md"):
    text = " ".join((refs / name).read_text().split())
    skills_path = "`<resolved skills dir>/<name>/SKILL.md`" if name == "lane-template.md" else "`../<name>/SKILL.md`"
    assert skills_path in text, name
    assert "`pr-text`" in text, name
common = " ".join((refs / "lane-rules.md").read_text().split())
for phrase in ("never STATE", "never permits a resend, fallback", "An unreadable prompt or named input means blocked",
               "held instructions are delivered through `lane instruct`", "Don't ask or write a card",
               "answered in pane at <time>: <text>", "outside the grant, stop for the human and use a card",
               "don't set it to `null`", "If `lane status` can't read it, rewrite it with the file-write tool"):
    assert phrase in common, phrase
assert not (refs / "legacy-herdr.md").exists()
opinion = " ".join((skills / "second-opinion-core/SKILL.md").read_text().split())
for phrase in ("explicitly delegates plan corrections within an already-approved design",
               "explain each rejection", "design, scope or authority still pauses",
               "Standalone mode returns findings only"):
    assert phrase in opinion, phrase
PY
  [ "$status" -eq 0 ] || { echo "$output"; false; }
}

@test "claude lane settings template is generic JSON with placeholders and credential denies" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import json
import sys

skill = Path(sys.argv[1])
raw = (skill / "references/claude-lane-settings.json").read_text()
perms = json.loads(raw)["permissions"]
assert perms["defaultMode"] == "auto"
assert perms["additionalDirectories"] == ["<worktree-root>", "<canonical-checkout>", "<project-local>"]
assert "Edit(<canonical-checkout>/**)" in perms["deny"]
assert not [rule for rule in perms["deny"] if rule.startswith("Write(")]
for secret in ("~/.ssh/**", "~/.claude/.credentials.json", "~/.codex/auth.json", "~/.config/gh/hosts.yml"):
    assert f"Read({secret})" in perms["deny"], secret
assert "Bash(gh pr merge:*)" in perms["deny"]
assert "dotfiles" not in raw.lower()
notes = (skill / "references/harness-notes.md").read_text()
assert "## Subscription lanes (Claude Code, Codex)" in notes
for name in ("codex-review.sh", "claude-review.sh", "pi-review.sh"):
    assert f"scripts/{name}" in notes, name
PY
  [ "$status" -eq 0 ] || {
    echo "$output"
    false
  }
}

# Only the stubs and the tools the review scripts use, so a host's real reviewer never runs.
review_path() {
  local tool
  mkdir -p "$TEST_ROOT/review-bin"
  for tool in basename bash cat dirname git grep mktemp python3 rm; do
    ln -sf "$(command -v "$tool")" "$TEST_ROOT/review-bin/$tool"
  done
  printf '%s' "$STUB_BIN:$TEST_ROOT/review-bin"
}

prepare_open_source_review() {
  mkdir -p "$TEST_ROOT/repo" "$TEST_ROOT/no-dotfiles/libexec"
  git -C "$TEST_ROOT/repo" init -q
  git -C "$TEST_ROOT/repo" config user.email test@example.invalid
  git -C "$TEST_ROOT/repo" config user.name Test
  printf '%s\n' '{"mode":"open-source"}' >"$TEST_ROOT/repo/.review-model.json"
  git -C "$TEST_ROOT/repo" add .review-model.json
  git -C "$TEST_ROOT/repo" commit -qm policy
  git -C "$TEST_ROOT/repo" update-ref refs/remotes/origin/main HEAD
  git -C "$TEST_ROOT/repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/main
}

@test "review scripts reject bad arguments and missing reviewers without output files" {
  printf 'review\n' >"$TEST_ROOT/prompt.md"
  prepare_open_source_review
  local reviewer_path
  reviewer_path=$(review_path)
  for script in codex-review.sh claude-review.sh; do
    run bash "$SKILL_DIR/scripts/$script"
    [ "$status" -eq 2 ]
    [[ "$output" == *"usage: $script"* ]]
    run bash "$SKILL_DIR/scripts/$script" "$TEST_ROOT/missing.md" "$TEST_ROOT/out"
    [ "$status" -eq 2 ]
    [[ "$output" == *"prompt file not readable"* ]]
    run bash "$SKILL_DIR/scripts/$script" "$TEST_ROOT/prompt.md" "$TEST_ROOT/nodir/out"
    [ "$status" -eq 2 ]
    [[ "$output" == *"output directory missing"* ]]
    ln -sf "$TEST_ROOT/prompt.md" "$TEST_ROOT/alias.stderr"
    run bash "$SKILL_DIR/scripts/$script" "$TEST_ROOT/prompt.md" "$TEST_ROOT/alias"
    [ "$status" -eq 2 ]
    [[ "$output" == *"would overwrite the prompt"* ]]
    # Not `run`: it warns on 127, which is the intended "command not found" status.
    status=0
    output=$(DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$reviewer_path" bash "$SKILL_DIR/scripts/$script" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out" 2>&1) || status=$?
    [ "$status" -eq 127 ]
    [[ "$output" == *"not found on PATH"* ]]
  done
  [ "$(cat "$TEST_ROOT/out.exit")" = 127 ]
}

@test "codex review reads the prompt from stdin to EOF, runs read-only and records output and exit" {
  printf 'find bugs\n' >"$TEST_ROOT/prompt.md"
  prepare_open_source_review
  local reviewer_path
  reviewer_path=$(review_path)
  stub_command codex 'printf "%s\n" "$@" >"$TEST_ROOT/args"; cat >"$TEST_ROOT/stdin"; echo findings; echo warn >&2; exit 3'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$reviewer_path" run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 3 ]
  [[ "$output" == *3* ]]
  [ "$(cat "$TEST_ROOT/out.md")" = findings ]
  [ "$(cat "$TEST_ROOT/out.stderr")" = warn ]
  [ "$(cat "$TEST_ROOT/out.exit")" = 3 ]
  [ "$(cat "$TEST_ROOT/stdin")" = "find bugs" ]
  [ "$(cat "$TEST_ROOT/args")" = "$(printf '%s\n' exec --skip-git-repo-check --sandbox read-only --model gpt-6.1-sol --json -- -)" ]

  rm "$STUB_BIN/codex"
  stub_command mise 'printf "%s\n" "$@" >"$TEST_ROOT/args"; cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"mise-findings"}}'\'' '\''{"type":"turn.completed","usage":{}}'\'''
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$reviewer_path" run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [ "$(cat "$TEST_ROOT/out.exit")" = 0 ]
  [ "$(head -5 "$TEST_ROOT/args" | tr '\n' ' ')" = "exec -- codex exec --skip-git-repo-check " ]
  grep -Fxq gpt-6.1-sol "$TEST_ROOT/args"
}

@test "codex review fails when bwrap could not start the sandbox, though codex exited 0" {
  printf 'find bugs\n' >"$TEST_ROOT/prompt.md"
  prepare_open_source_review
  local reviewer_path
  reviewer_path=$(review_path)
  stub_command codex 'cat >/dev/null; echo "I could not read the files."; echo "bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted" >&2'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$reviewer_path" run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 69 ]
  [ "$(cat "$TEST_ROOT/out.exit")" = 69 ]
  [[ "$output" == *"Codex's sandbox could not run commands"* ]]
  grep -q "codex sandbox -- true" "$TEST_ROOT/out.stderr"

  # Another uid-map failure, and an output prefix that starts with a dash.
  stub_command codex 'cat >/dev/null; echo "bwrap: setting up uid map: Permission denied" >&2'
  (cd "$TEST_ROOT" && DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$reviewer_path" bash "$SKILL_DIR/scripts/codex-review.sh" prompt.md -out) || status=$?
  [ "$(cat "$TEST_ROOT/-out.exit")" = 69 ]

  # A nonzero codex exit is kept, and other bwrap lines or warnings leave a 0 alone.
  stub_command codex 'cat >/dev/null; echo "bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted" >&2; exit 4'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$reviewer_path" run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 69 ]
  stub_command codex 'cat >/dev/null; printf '\''%s\n'\'' '\''{"type":"item.completed","item":{"type":"agent_message","text":"findings"}}'\'' '\''{"type":"turn.completed","usage":{}}'\''; echo "warning: bubblewrap not on PATH" >&2; echo "bwrap: execvp foo: No such file or directory" >&2'
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$reviewer_path" run bash "$SKILL_DIR/scripts/codex-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [[ "$output" == *0* ]]
}

@test "claude review sends the prompt on stdin with edit and shell tools disallowed" {
  printf 'find bugs\n' >"$TEST_ROOT/prompt.md"
  prepare_open_source_review
  local reviewer_path
  reviewer_path=$(review_path)
  stub_command claude 'printf "%s\n" "$@" >"$TEST_ROOT/args"; cat >"$TEST_ROOT/stdin"; printf '\''%s\n'\'' '\''{"type":"system","subtype":"init","model":"claude-opus-5-5"}'\'' '\''{"type":"assistant","message":{"model":"claude-opus-5-5","content":[{"type":"text","text":"findings"}]}}'\'' '\''{"type":"result","subtype":"success","is_error":false,"result":"findings"}'\'''
  DOTFILES="$TEST_ROOT/no-dotfiles" REVIEW_MODEL_REPO_ROOT="$TEST_ROOT/repo" PATH="$reviewer_path" run bash "$SKILL_DIR/scripts/claude-review.sh" "$TEST_ROOT/prompt.md" "$TEST_ROOT/out"
  [ "$status" -eq 0 ]
  [[ "$output" == *0* ]]
  [ "$(cat "$TEST_ROOT/stdin")" = "find bugs" ]
  [ "$(cat "$TEST_ROOT/out.md")" = findings ]
  [ "$(cat "$TEST_ROOT/out.exit")" = 0 ]
  grep -Fxq -- claude-opus-5-5 "$TEST_ROOT/args"
  grep -Fxq -- --restricted "$TEST_ROOT/args"
  grep -Fxq -- stream-json "$TEST_ROOT/args"
}

@test "shared coordinator base: ownership split, base files, templates and scripts" {
  run python3 - "$SKILL_DIR" <<'PY'
from pathlib import Path
import re
import sys

skill = Path(sys.argv[1])
refs = skill / "references"
flat = lambda path: " ".join(path.read_text().split())
main = flat(skill / "SKILL.md")
where = " ".join((skill / "SKILL.md").read_text().split("## Where things live\n", 1)[1].split("\n## ", 1)[0].split())
# Skill = process, fleet file = machines, overlay = project facts; the fleet path is a parameter.
for phrase in ("**Who owns what:**", "shared coordinator habits", "base-rules.md", "lane-rules.md", "fleet file",
               "configured path", "never copy it", "project overlay"):
    assert phrase in where, phrase
assert not re.search(r"~/coordinators|/home/", (skill / "SKILL.md").read_text()), "fleet path must not be hard-coded"
base = flat(refs / "base-rules.md")
for phrase in ("Stop for the human", "Only the coordinator writes STATE", "pre-approved only where the overlay",
               "Re-check live before any ask", "`scripts/asks.py`", "`MERGEABLE`", "`MERGED`",
               "every review body since the last push", "`coordinator.py now`", "not a ruling",
               "one deciding question at a time", "rewritten in the human's voice",
               "Never pick a cloud subscription, region or resource group", "never `git add -A`",
               "installed bundled coordinator's start, recovery and input contract",
               "never invent a second launch recipe", "exact title over a plain list", "At most about three areas", "disposable",
               "restriction ships with a check", "Learnings live with their subject", "`/cold-read`",
               "An entry isn't permission", "30+ minutes", "not done, no open question",
               "nudge a confirmed stall within an hour", "Sweep every 30 minutes",
               "schedule a manual return with a timer", "`done` or `acknowledged` reply",
               "do the fix, review, report; nothing else", "you repeat a stale belief twice",
               "Run the full local suite once before first publish", "fixes in new commits",
               "targeted local tests", "After two bot rounds", "existing merge gate",
               "append-only", "only with `lane publish`",
               "If a Claude Code lane started on the controller lacks that permission, the starting coordinator runs `lane publish TASK --by ID`",
               "on the controller, with `--dry-run` first", "it can't update a PR from another branch",
               "For public and private repos alike", "non-empty `private_words` list", "controller config.",
               "with the human at enrollment", "Never put the words in the repo",
               "Matching ignores case and uses whole words or phrases (`host-1` doesn't match `host-1040`)",
               "For public targets, `lane publish` checks the branch, PR title and body, added diff lines, commit messages, identities and paths",
               "security-concerns register", "one at a time",
               "- YYYY-MM-DD: what happened · what the human wanted · generic? (y/n)", "one skill PR a week",
               "citing the merged commit", "Fleet file: <path>", "Reading a lane you cannot see",
               "bundled skill's status, report and instruction mechanics", "never to paste a prompt"):
    assert phrase in base, phrase
rules = flat(refs / "lane-rules.md")
for phrase in ("sends this file **as it is**", "never copies or rewrites it", "### On a lane worker",
               "numbered report path", "Do not ask the human to retry the bot or enable paid credits",
               "`Observed:` line", "flaky test", "**Setup burden:**", "Progress over edge cases",
               "Obstacles inside the approved scope", "On an open PR, fix only findings",
               "another OS, running as root, symlinks, concurrency", 'says "I"',
               "Never delete a token or credential file the human saved", "A limit in your prompt protects something",
               "until a project migrates", "never end your turn while background work",
               "base-rules.md#pace-and-risk", "CI green at the PR head is still required",
               "bounded poll (at most about 9 minutes per call)", "shows the lane working"):
    assert phrase in rules, phrase
closeout = flat(skill.parent / "pr-closeout/SKILL.md")
for text in (base, rules, closeout):
    assert "only with `lane publish`" in text
for text in (base, rules):
    assert "unless the owner records permission for lanes to use plain `git push` and `gh pr create` in the project's own rules" in text
    assert "Those commands don't run Lanes' `private_words` check; project privacy rules still apply" in text
for phrase in ("Pi lanes with the controller mailbox use `lane publish --request` unless the project's own rules record that permission",
               "A Claude Code lane started on the controller without that permission commits its work",
               "leaves a clean worktree, and reports the PR title and body. It stops for its starting coordinator to publish",
               "Review fixes use the same handoff without new PR text",
               "If the prompt authorizes a step these rules assign to you",
               "For publication, follow the [lane or coordinator path above](#worktrees-and-pull-requests)"):
    assert phrase in rules, phrase
assert "For standalone closeout, push only the PR branch" in closeout
assert not (refs / "common-rules-template.md").exists(), "one source for lane rules"
# Templates: the lanes prompt headings, a word budget and the STATE-archive.md archive.
lane = (refs / "lane-template.md").read_text()
assert [h for h in re.findall(r"(?m)^# .+$", lane)] == ["# Goal", "# Scope", "# Done when", "# Report location"]
assert "lane-rules.md" in lane and "Each limit says what it protects" in lane
assert "Never tell a lane to stop and ask with a question card for an in-grant step." in lane
state = flat(refs / "state-template.md")
assert "word budget" in state and "200 lines" not in state
assert "STATE-archive.md" in state
assert "bundled coordinator's task closure" in state
assert "read-only legacy history" in state
assert not (refs / "closed-template.md").exists()
fleet = (refs / "fleet-template.md").read_text()
for heading in ("## Machines", "## Harness", "## Disk", "## Retired"):
    assert heading + "\n" in fleet, heading
assert "Disk floor:" in fleet and "Writer:" in fleet
coordination = flat(refs / "coordination-template.md")
assert "Fleet file:" in coordination and "coordinator.py" in coordination
for phrase in ("`private_words`", "<controller project config location>",
               "changes approved by <human approver>", "never the words themselves"):
    assert phrase in coordination, phrase
for script in ("coordinator.py", "asks.py"):
    assert (skill / "scripts" / script).is_file(), script
assert "coordinator.py weekly" in main and "`scripts/coordinator.py`" in main
PY
  [ "$status" -eq 0 ] || {
    echo "$output"
    false
  }
}
