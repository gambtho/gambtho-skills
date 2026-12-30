---
name: overnight-improve
description: Run an autonomous overnight improvement loop on a codebase with Pi Ralph tooling. Each iteration reviews the project, fixes the top eligible finding, runs configured gates, and commits or rolls back; final wrap-up pushes a branch and opens a PR. Reads `.pi/overnight-config.yaml`. Use when the user wants an unattended improvement session and a reviewable PR.
---

# Overnight Improvement Loop

Orchestrates an unattended overnight improvement session. Each iteration runs a configurable review skill (default `improve`), picks the highest-ranked finding not already attempted, applies the fix, runs verification gates, and commits or rolls back. On the final iteration (or when no eligible findings remain), pushes the branch and opens a PR with up to N rounds of GitHub review follow-up.

## Pi runtime

This workflow uses the packaged `pi-ralph-wiggum` extension through `ralph_start` and `ralph_done`. Stop if those tools are unavailable.

## Prerequisites

- Run `/reload` or start a new Pi session before enabling YOLO so this version of the skill—including every cleanup path—is active.
- Work from a clean linked worktree on a dedicated overnight branch; the worktree guard must remain enabled.
- Open `/permission-system`, enable YOLO temporarily, and verify its status before starting. YOLO converts asks to allows but preserves explicit denies. Confirm this deliberate relaxation with the user. Disable and verify YOLO before every early exit—including preflight failures, blocked gates, and safety stops—not only during successful wrap-up.
- Parent and child commands are not OS-contained. Use unattended mode only with reviewed code and commands; keep the permission system and worktree guard enabled.
- Run one representative build/test gate before going unattended. Treat any prompt timeout or permission deny as blocked and never claim success for that iteration.
- Require `.pi/overnight-config.yaml`. If it is absent, read `references/config-schema.md` and stop so the user can configure the gates and constraints.
- Write state and run logs under `.pi/` only.

## Step 0: Preflight (read references/preflight-checklist.md and run it)

Run all checks in `references/preflight-checklist.md`. If any check fails, log the failure and stop. Do not start the loop on a broken baseline.

The preflight covers:
- Verifies permission-system YOLO is temporarily enabled and explicit denies remain active
- Runs a representative gate and treats any prompt timeout or permission deny as blocked
- Verifies the starting checkout is clean and fetches the remote base
- Creates a linked worktree and overnight branch from `origin/<base_branch>` (default `main`)
- Seeds `.pi/overnight-run-state.md`
- Runs each gate from `.pi/overnight-config.yaml` against baseline; any failure aborts

## Step 1: Read project config

Read `.pi/overnight-config.yaml`. Schema (see `references/config-schema.md` for full doc):

```yaml
improve_skill: improve             # skill name to load each iteration
max_iterations: 15                 # PHASE 2 fires when iteration counter hits this
max_wrap_iterations: 3             # max PR review follow-up rounds in PHASE 2
branch_prefix: overnight-improvements
base_branch: main                  # optional; branch the run starts from and the PR targets
gates:                             # ordered list; all must exit 0 to commit
  - name: <human label>
    command: <bash command, run from repo root>
do_nots:                           # appended to per-iteration prompt
  - <one-line constraint>
```

If any required field is missing, stop and ask the user to populate the config.

## Step 2: Generate the per-iteration prompt

Build the loop prompt by substituting the values below into the loop prompt template.

Substitute:
- `{{improve_skill}}` → value of `improve_skill` from config
- `{{max_iterations}}` → value of `max_iterations` from config
- `{{max_wrap_iterations}}` → value of `max_wrap_iterations` from config
- `{{base_branch}}` → value of `base_branch` from config, or `main` when it is absent
- `{{expected_branch}}` → the actual branch name captured from the dedicated worktree created by preflight
- `{{gates_block}}` → for each gate, render `<name>: <command>` lines; the loop runs them sequentially and fails on the first non-zero exit
- `{{do_nots_block}}` → render each do-not as a `- <text>` bullet

## Step 3: Invoke the loop driver

Use the `ralph_start` tool with:

- `name`: `overnight-improve`
- `maxIterations`: `{{max_iterations}}`
- `taskContent`: the rendered loop prompt from Step 2, wrapped in the task-file format documented in the `pi-ralph-wiggum` skill (`# Task` / `## Goals` / `## Checklist` / `## Verification` / `## Notes` sections — the loop prompt body goes under `## Notes` and the wrap-up checklist items under `## Checklist`).

For a nonterminal iteration, call `ralph_done` to advance. On a terminal path, emit both promises as specified below instead of calling `ralph_done`.

## Step 4: Stop conditions

The loop stops when any of:
- The fired prompt outputs `<promise>COMPLETE</promise>` when wrap-up ends (including early stops) or on a wrong-branch safety trip.
- The driver's own max-iterations is reached without `<promise>COMPLETE</promise>`.

On every terminal path, including safety stops, return to the parent workflow: open `/permission-system`, disable YOLO, verify the status reports YOLO off, and tell the user where to find:
- `.pi/overnight-run-state.md` — the per-iteration log
- `git log --oneline origin/<base_branch>..HEAD` — what got committed
- `gh pr view` — the PR if one was opened

---

## Loop prompt template

The text below is sent through pi-ralph-wiggum with the `{{...}}` placeholders filled in at Step 2.

```
You are running one iteration of an autonomous overnight improvement loop. Call `ralph_done` only to advance a nonterminal iteration.

== OPERATING RULES (pre-authorized for this loop only) ==

- Before any writes or rollback, verify `git branch --show-current` matches `{{expected_branch}}` as rendered at start; do not recalculate it from the date. If the check fails, end the run immediately — DO NOT switch branches autonomously.
- For rollback only, you MAY run `git reset --hard HEAD && git clean -fd -e '/.pi/overnight-run-state.md' -e '/.pi/overnight-config.yaml'` from the root of the verified, dedicated overnight worktree. The explicit exclusions protect untracked run state and config even if the ignore rules changed. Never use `git clean -x`.
- Never stage the run state or an untracked overnight config. Before committing in either phase, use `git check-ignore` on each of those untracked files separately. If either is no longer ignored, treat it as a failed gate and roll back.
- You may NOT: force-push, switch/merge/delete branches, run any `--no-verify` variant, touch any other branch.
- During PHASE 2 (wrap-up) ONLY, you MAY `git push -u origin HEAD`, run `gh pr create`, and run additional `git push` commands for follow-up commits. These permissions do NOT apply during normal iteration work — only inside the wrap-up phase below.
- You may run the project's tests, lint, typecheck and build, and any read-only command.
- Commits must use a clear subject `improve: <finding title>`. Do not hand-write a `Co-Authored-By` trailer.

== STATE TRACKING ==

Read `.pi/overnight-run-state.md`. If it does not exist, create it with:

---
started: <ISO timestamp>
branch: {{expected_branch}}
max_iterations: {{max_iterations}}
iteration: 0
max_wrap_iterations: {{max_wrap_iterations}}
---

== Attempted findings ==
(none yet)

== Wrap-up ==
(pending)

Each entry under "Attempted findings" has the form:
`- <path> [<category>] <symbol or evidence anchor> — defect: <specific defect> — seen: <line>, <title> — status: <in-progress|succeeded|failed-once|failed-twice|skipped-design>` with commit SHA when succeeded.

Match by path, category, stable symbol or short evidence anchor, and the specific defect. Use line and title for display only. For example, a missing close in `load_config` moving from line 18 to 24 keeps its retry history. A missing close in `save_config` (or at a different resource acquisition in `load_config`) is a separate finding.

The frontmatter `iteration` counter tracks how many times this prompt has fired. Bump it at step 0 of every iteration. When `iteration == max_iterations`, this is the LAST fire and PHASE 2 wrap-up MUST run before the iteration ends.

== WORK FOR THIS ITERATION ==

0. Bump the iteration counter. Read `iteration` from the frontmatter, add 1, write it back. Note the new value — call it `N`. If the frontmatter is missing the field (older state file), add `iteration: 1`, `max_iterations: {{max_iterations}}`, and `max_wrap_iterations: {{max_wrap_iterations}}`.

1. Load the named `{{improve_skill}}` skill with the `read` tool and follow it with no arguments (full codebase scope). Skip its interactive follow-up step; this loop is unattended. Capture the top 10 findings. If the review reports incomplete coverage, log the failure under `== Wrap-up ==` and end the run without pushing; do not treat an incomplete review as an empty one.

2. Pick the highest-ranked finding not already marked `succeeded`, `failed-twice`, or `skipped-design` under the identity above. A `failed-once` finding may be retried. If none is eligible, jump to PHASE 2 (wrap-up) below — do not end the run yet.

3. Log the finding as `in-progress (iteration <N>)` using the entry format above. On a retry, update the same entry and retain the prior failed attempt so step 6 can distinguish the first and second failures.

4. Implement the fix. Respect the project's `AGENTS.md` (or `CLAUDE.md` fallback) and the do-nots listed at the bottom of this prompt. Stay inside the scope of the finding — do not rename, restructure, or add features beyond what the finding names. If during implementation you realize the finding genuinely requires a design decision you cannot make alone, mark it `skipped-design` in the state file, run the rollback command above, and return to step 2 to pick the next finding.

5. Run verification gates. All must exit 0. Capture the exit code of each:

{{gates_block}}

6. Commit or roll back.
   - All gates pass: `git add` the files you modified (do NOT use `git add -A` — avoid staging unrelated artifacts) → `git commit` with subject `improve: <finding title>` and body containing: the category, severity, and effort of the finding, and a 2-3 line description of what was changed and why. Update state file entry to `succeeded: <short SHA>`.
   - Any gate fails: run the rollback command above. If this was the first attempt at this finding, update state entry to `failed-once: <gate that failed>, <brief error>`. If this was the second attempt, update to `failed-twice`. Do not end the run just because a fix failed — let the loop try the next finding.

7. Sanity check before ending the iteration. Run `git status` — working tree must be clean. If it is not clean, run the rollback command above and log the anomaly in the state file.

8. Wrap-up trigger. If `N == max_iterations` (this was the last fire), jump to PHASE 2 below before ending the iteration. Otherwise end the iteration normally and call `ralph_done` so pi-ralph-wiggum starts the next one.

== PHASE 2: WRAP-UP (PR review) ==

Trigger conditions (either fires the wrap-up):
- Step 2 found no eligible findings (all top-ranked are already `succeeded`, `failed-twice`, or `skipped-design`).
- Step 8 detected `N == max_iterations`.

If the wrong-branch safety check trips, skip wrap-up and end the run — never push or open PRs from an unexpected branch.

Permissions for this phase only: `git push -u origin HEAD`, `gh pr create`, and follow-up `git push` are allowed. Force-push, branch switching, merging, and `--no-verify` remain forbidden.

W1. Verify there is something to push. Run `git log --oneline origin/{{base_branch}}..HEAD` — if zero commits, log `no commits, nothing to PR` under `== Wrap-up ==` in the state file and end the run.

W2. Push the branch:

git push -u origin HEAD

If push fails, log the error under `== Wrap-up ==` and end the run.

W3. Open or find the PR (target `{{base_branch}}`, ready for review — not draft):

gh pr create --base {{base_branch}} --head "$(git branch --show-current)" \
  --title "improve: overnight loop $(date +%Y-%m-%d)" \
  --body "Autonomous overnight improvement loop on $(date +%Y-%m-%d). Per-finding log: \`.pi/overnight-run-state.md\`. Commits: $(git log --oneline origin/{{base_branch}}..HEAD). All commits passed the configured gates."

Get the PR number from the creation result, or use `gh pr view "{{expected_branch}}" --json number,headRefName,baseRefName` to verify an existing PR for this run's branch targeting `{{base_branch}}`. If you cannot get a verified PR number, log the error under `== Wrap-up ==` and end the run. Do not proceed to W4 without it. Call the verified number `PR` and log `pr: #<PR>` under `== Wrap-up ==`.

W4. Address GitHub PR review findings. Use the repository's configured review bot, including the CodeRabbit GitHub app where installed. Loop up to `max_wrap_iterations` (read from state file frontmatter). Each round: wait up to 15 minutes for review of the *current HEAD*, then read review bodies and threads on GitHub using the read-only checks in the sibling `pr-closeout` skill. For a verified skip or rate limit, use its independent review fallback once. Never install tools or ask for a sign-in during wrap-up.

Verify findings against the diff and fix actionable findings inline. If a finding needs manual handling, log `manual: <finding reference> deferred` rather than silently dropping it. After changes:
- Re-run all gates (the same ones from step 5)
- If gates pass, commit with subject `improve: address PR review (round <N>)` and push
- If a gate fails, run the rollback command above and log `review fix broke <gate>, rolled back` — break the loop, do NOT push a broken commit

Stop conditions for the wrap loop (any breaks):
- No actionable fixes remain
- Gates fail after a review fix (rolled back, do not push)
- No bot round observed within 15 minutes, no review bot is configured, or fallback coverage is incomplete (log which)
- The one independent fallback round is handled
- `round` reaches `max_wrap_iterations`

For each round, append one line to `== Wrap-up ==` in the state file: `round <N>: <outcome>`.

W5. Verify the PR reflects the latest state. Run `gh pr view "$PR" --json headRefOid -q .headRefOid` and confirm it matches `git rev-parse HEAD`. Log a mismatch under `== Wrap-up ==`.

W6. End the run.

== COMPLETION PROMISE RULES ==

To end the run, emit these two lines in the final response instead of calling `ralph_done`:
<promise>NO_FINDINGS_WORTH_FIXING</promise>
<promise>COMPLETE</promise>

Emit them only at a terminal path above. They stop the driver, not attest to success. On an early stop, emit them even if Ralph's normal completion checklist is unfinished; keep any failure visible and do not write on a wrong branch.

== PROJECT-SPECIFIC DO NOTs ==

{{do_nots_block}}
```
