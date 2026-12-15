---
name: polish-pr
description: Check out a PR into a worktree, run /polish --fix, commit the auto-fixes, prompt before pushing to the PR branch, and summarize fixed vs deferred findings
argument-hint: "<PR URL or number>"
---

# Polish PR — Auto-Fix a PR from the Outside

**Target PR**: $ARGUMENTS

Given a PR, this command:

1. Checks the requested PR out into a new, detached worktree; leaves any existing worktrees alone
2. Runs `/polish --fix` against the full PR diff (merge-base..HEAD)
3. Commits whatever `/polish` auto-fixed
4. Prompts for confirmation, then pushes back to the PR branch
5. Prints a summary of what was fixed vs. what was deferred (the NEEDS REVIEW items `/polish` is not safe to auto-fix)
6. Offers to apply any deferred items interactively (preserves the worktree until the user says otherwise)
7. Removes only this run's worktree, and only when it is clean and has no unpublished commits

## What gets fixed vs deferred

`/polish --fix` is conservative on purpose. It auto-applies **only behavior-preserving cleanups**: dead code/imports, standard-library replacements that are semantically identical, tautological comments, verified-closed vestigial TODOs, and simple guard-clause flattening in functions without cleanup logic.

Bugs, security issues, over-engineering, naming, pattern-adherence, and anything at MEDIUM confidence are **reported, not fixed** — those require human judgment. Do not expect this command to fix logic bugs.

---

## Phase 0: Validate & parse the argument

**Narration rule for this command**: keep the running narration minimal. Do not announce each Phase. The moments that warrant a one-line update are (a) right after Phase 0d when the PR is identified, (b) in Phase 1 if existing worktrees are left alone, and (c) right before Phase 4d when the push confirmation prompt is shown. Everything else speaks for itself via tool output.

### 0a: Require the argument

If `$ARGUMENTS` is empty, print and **STOP**:
```
ERROR: Please provide a PR URL or number.
Usage: /polish-pr <PR URL or number>
Examples:
  /polish-pr https://github.com/owner/repo/pull/123
  /polish-pr 123
```

### 0b: Verify `gh` auth

Run `gh auth status`. If it fails, print and **STOP**:
```
ERROR: GitHub CLI is not authenticated. Run `gh auth login` first.
```

### 0c: Parse OWNER / REPO / PR_NUMBER

- **Full URL** (`https://github.com/{OWNER}/{REPO}/pull/{NUMBER}`): extract the three parts.
- **Bare number**: use the current repo context.
  1. `gh repo view --json owner,name --jq '{owner: .owner.login, name: .name}'`
  2. Fallback: parse `git remote get-url origin` for `{OWNER}/{REPO}`.
  3. If both fail, print an error and **STOP** — ask for a full URL.

### 0d: Load PR metadata

Use the GitHub API with the parsed `OWNER`, `REPO` and `PR_NUMBER` (GitHub.com
only). Use this same lookup and validation before pushing:

```bash
read_pr() {
  gh api --hostname github.com "repos/$OWNER/$REPO/pulls/$PR_NUMBER"
}
pr_target() {
  jq -er --arg repo "$OWNER/$REPO" --arg number "$PR_NUMBER" '
    select(.state == "open" and (.number | tostring) == $number)
    | select((.base.repo.full_name | ascii_downcase) == ($repo | ascii_downcase))
    | select(.head.repo.full_name | test("^[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+$"))
    | select(.head.ref | type == "string" and length > 0)
    | select(.head.sha | test("^[a-f0-9]{40}$"))
    | [.head.repo.full_name, "refs/heads/\(.head.ref)", .head.sha] | @tsv
  '
}
```

Run `PR_JSON=$(read_pr)` and `TARGET=$(pr_target <<< "$PR_JSON")`; if either
fails, report that the requested open PR or its head repository could not be
verified and **STOP**. Read `HEAD_REPO`, `HEAD_REF` and `EXPECTED_HEAD` with
`IFS=$'\t' read -r HEAD_REPO HEAD_REF EXPECTED_HEAD <<< "$TARGET"`. If
`git check-ref-format "$HEAD_REF"` fails, stop.
Set `HEAD_URL="https://github.com/$HEAD_REPO"` and
`BASE_REPO_URL="https://github.com/$OWNER/$REPO"`. Store `.base.ref` as
`BASE_BRANCH`, plus `.html_url` and `.title` as `url` and `title`. Warn if `.draft`
is true, then print **"Polishing PR #{PR_NUMBER}: {title}"**.

---

## Phase 1: Set up an isolated worktree

### 1a: Report existing directories and reserve a new worktree

Even a clean matching worktree may belong to an active run. Do not reuse,
modify, prune, or remove any existing match, registered here or not.
Run from the invoking clone:

```bash
TMP_ROOT=${TMPDIR:-/tmp}
PREFIX=polish-pr-$OWNER-$REPO-$PR_NUMBER
roots=("$TMP_ROOT")
if [ "$TMP_ROOT" != /tmp ]; then roots+=(/tmp); fi
for root in "${roots[@]}"; do
  for dir in "$root/$PREFIX"-*; do
    if [ -e "$dir" ] || [ -L "$dir" ]; then printf 'Leaving existing directory: %s\n' "$dir"; fi
  done
done
WT=$(mktemp -d "$TMP_ROOT/$PREFIX-XXXXXXXX") && git worktree add --detach "$WT"
```

Record `WT` as owned only if `git worktree add` succeeds. On failure, stop and
report the path if allocated; do not force cleanup.

### 1b: Check out the requested PR

Use the base repository's exact PR ref, not the clone's default remote or a
bare `gh pr checkout` number. Fetch into the new worktree so `FETCH_HEAD` is
not shared with a concurrent run:

```bash
(
  set -e
  cd "$WT"
  effective_url=$(git ls-remote --get-url "$BASE_REPO_URL")
  test "$effective_url" = "$BASE_REPO_URL"
  git -c http.followRedirects=false fetch --no-tags "$BASE_REPO_URL" "refs/pull/$PR_NUMBER/head"
  fetched=$(git rev-parse --verify 'FETCH_HEAD^{commit}')
  test "$fetched" = "$EXPECTED_HEAD"
  git checkout --no-overwrite-ignore --detach "$fetched"
)
```

If any check fails, report the mismatch or Git error and **STOP**; do not try
another remote or branch. On success, run all subsequent Git and polish steps
in `WT` unless explicitly stated otherwise.

---

## Phase 2: Resolve the polish base commit

Fetch the exact base branch from Phase 0d, not the contributor's fork or a
cached `origin` ref.

```
git fetch --no-tags "${BASE_REPO_URL}" "refs/heads/${BASE_BRANCH}" &&
  BASE_REF=$(git rev-parse --verify 'FETCH_HEAD^{commit}') &&
  BASE=$(git merge-base "${BASE_REF}" HEAD) &&
  git log --oneline "${BASE}..HEAD"
```

- If fetching, resolving the fetched commit, calculating the merge-base, or listing commits fails, report the failure and **STOP**. Never fall back to `origin/{baseRefName}` or a stale cached ref.
- If `BASE` is empty or the log is empty, **STOP** — the PR has no commits vs. its base (likely an up-to-date or empty PR).
- Print the commit list so the user can see what's in scope before `/polish` runs.

Why merge-base rather than the first PR commit: `/polish` treats its argument as the **exclusive** lower bound (`BASE..HEAD`). Using merge-base puts the first PR commit *inside* the analyzed range.

---

## Phase 3: Run `/polish` in fix mode

Immediately before editing, run this gate in `WT` (use this same gate before
each deferred edit pass, setting `START_HEAD` to the then-current run commit):

```bash
(
  set -e
  cd "$WT"
  head=$(git rev-parse --verify HEAD)
  status=$(git status --porcelain --untracked-files=all --ignore-submodules=none)
  test "$head" = "$START_HEAD" && test -z "$status"
)
```

For the first pass use `START_HEAD=$EXPECTED_HEAD`. On failure, report the
worktree path and stop without editing, staging or cleaning up. Otherwise
load `polish-core` with the `read` tool and follow it with `{BASE} --fix` in `WT`.

Capture polish's **FIXED**, **NEEDS REVIEW**, and **Project review** sections. Count `M` as the unique deferred findings across NEEDS REVIEW and Project review, preserving their numbering, source/item associations, and report-only action; do not count cross-listed duplicates twice. Retain project profile sources, branch currency, verification status, and coverage even when there are no findings.

Set `PROJECT_REVIEW_INCOMPLETE=true` if project coverage is incomplete (a required item is not checked, or the reviewer failed/timed out); `not applicable` is not incomplete. Missing Project review output is also incomplete, not a clean review. This flag must survive through summary and cleanup independently of `M`.

If `/polish` reports no FIXED items, never commit. If there are unexpected
changes, stop and keep the worktree; otherwise skip to Phase 5.

---

## Phase 4: Commit & push (with confirmation)

### 4a: Check what changed

Inspect `git status --porcelain --untracked-files=all --ignore-submodules=none`
and `git diff`. If clean, skip the commit and report that there are no changes
to commit. Otherwise, require HEAD to still equal `START_HEAD`, an empty index
(`git diff --cached --quiet`), and every changed path and hunk to match a FIXED
item (or a selected deferred edit in Phase 5.5). If any check fails or the
changes cannot be attributed, report the mismatch, leave everything as-is and
stop. Do not commit staged or untracked changes found at this check.

### 4b: Stage only the verified files

Stage the verified tracked paths explicitly by name (`git add -- <paths>`),
never with `git add -A` or `git add .`. Inspect `git diff --cached` before
committing; stop and keep the worktree if it contains anything else.

### 4c: Commit

Use a HEREDOC for formatting:

```
git commit -m "$(cat <<'EOF'
polish: auto-fix {N} items via /polish-pr

Auto-fixed via /polish --fix against {BASE_SHORT}..HEAD:
- <short description of each FIXED item>
- ...

Deferred {M} items for human review (printed locally).
EOF
)"
```

Replace `{N}`, `{M}`, `{BASE_SHORT}` (7-char), and fill the bullet list from polish's FIXED section (one line per item, `file:line — description`).

Do **not** use `--no-verify`. If a pre-commit hook fails, surface the failure
and stop. After any successful commit, record its full SHA as `FIX_COMMIT`.

### 4d: Prompt before push

Print `FIX_COMMIT`, `git diff --stat "$EXPECTED_HEAD" "$FIX_COMMIT"`, and the
worktree path, then ask:
```
Push commit {FIX_COMMIT} to {HEAD_REPO}:{HEAD_REF}? [y/N]
(Declining keeps the worktree for inspection.)
```

**Only push after explicit affirmative confirmation.** Otherwise set
`PUSH_DECLINED`, go to Phase 5 and keep the worktree.

### 4e: Recheck the PR and push only the approved commit

In the same shell block as the push, use the `read_pr` and `pr_target`
functions from Phase 0d (define them again if using a new shell). Use the
pinned `HEAD_REPO`, `HEAD_REF`, `EXPECTED_HEAD`, `HEAD_URL` and `FIX_COMMIT`.
Do not use an upstream, a default push remote, or a bare branch name.

```bash
(
  set -eo pipefail
  cd "$WT"
  target=$(read_pr | pr_target)
  test "$target" = "$(printf '%s\t%s\t%s' "$HEAD_REPO" "$HEAD_REF" "$EXPECTED_HEAD")"
  test "$(git rev-parse --verify HEAD)" = "$FIX_COMMIT"
  git merge-base --is-ancestor "$EXPECTED_HEAD" "$FIX_COMMIT"

  git_target() {
    git -c "remote.polish-pr-target.url=$HEAD_URL" \
        -c "remote.polish-pr-target.pushurl=$HEAD_URL" \
        -c remote.polish-pr-target.mirror=false -c http.followRedirects=false "$@"
  }
  urls=$(git_target remote -v)
  push_urls=$(awk '$1 == "polish-pr-target" && $NF == "(push)" {print $2}' <<< "$urls")
  test "$push_urls" = "$HEAD_URL"
  test "$(git ls-remote --get-url "$HEAD_URL")" = "$HEAD_URL"
  tip=$(git ls-remote --exit-code --refs "$HEAD_URL" "$HEAD_REF")
  test "$tip" = "$(printf '%s\t%s' "$EXPECTED_HEAD" "$HEAD_REF")"
  git_target push --no-follow-tags --recurse-submodules=no \
    "--force-with-lease=$HEAD_REF:$EXPECTED_HEAD" \
    polish-pr-target "$FIX_COMMIT:$HEAD_REF"
)
```

The exact lease closes the race between checking the branch and pushing. It
is only a compare-and-swap guard here: the ancestry check forbids rewriting
history. Never use `--force`, a `+` refspec, an implicit lease, or `--no-verify`.
If verification or push fails, report the mismatch or error, keep the worktree
and **STOP**. Do not refresh the expected head and retry. On success, set
`EXPECTED_HEAD=$FIX_COMMIT` for any subsequent deferred edit pass.

---

## Phase 5: Summary

Print the final report:

```
/polish-pr — PR #{PR_NUMBER}: {title}
PR head: {HEAD_REPO}:{HEAD_REF} @ {EXPECTED_HEAD}

FIXED & PUSHED ({N}):
  ✓ file:line — description
  ...

DEFERRED FOR HUMAN REVIEW ({M}):
  Bugs & Security ({n}):
    1. ⚠ [Severity|Confidence] file:line — description
       Context: ...
       Suggested fix: ...
  Over-Engineering ({n}):
    2. ⚠ [Severity|Confidence] file:line — description
  Pattern Adherence ({n}):
  Comments / Dead Code / Structural ({n}):
  ...

PR: {url}
```

Reuse the exact grouping, numbering, and `[Severity|Confidence]` tags from both NEEDS REVIEW and Project review — do not rewrite or re-classify. Relabel generic findings as "DEFERRED FOR HUMAN REVIEW" and retain **Project review**, grouped by profile source/checklist item, alongside them. Include project findings in the deferred total `M` and interactive follow-up. Always print project currency, verification, and coverage, even with zero findings.

**Do not print a worktree status line here.** Phase 6 owns the final worktree decision, after Phase 5.5 has a chance to act on deferred items.

Special cases (summary-only; worktree lifecycle is decided in Phase 6):
- **Project review incomplete** → state "Project review incomplete — no clean verdict." Preserve the status/reason and worktree unless the user explicitly opts into cleanup; offer deferred findings normally if `M > 0`.
- **Nothing fixed, nothing deferred, project coverage complete** → "PR is clean per `/polish`. No changes needed." Phase 5.5 is skipped; Phase 6 checks whether the worktree can be removed.
- **Nothing fixed, items deferred** → omit `FIXED & PUSHED`, keep `DEFERRED`. Phase 5.5 then prompts the user — **do not remove the worktree before that prompt**.
- **Items fixed, nothing deferred** → omit `DEFERRED`. Phase 5.5 is skipped; Phase 6 handles per push outcome.
- **Push declined** (`PUSH_DECLINED`) → title: `/polish-pr — PR #{N} (NOT PUSHED — worktree kept)`. Include:
  - Committed SHA: `{SHORT_SHA}`
  - Worktree path: `{WT}`
  - Destination: `{HEAD_REPO}:{HEAD_REF}`. The worktree is detached; inspect or cherry-pick the commit before deciding what to do next.
- **Push failed** → report the error, committed SHA, verified destination (if known), and kept worktree path as in Phase 4e.

---

## Phase 5.5: Interactive follow-up on deferred items

**Skip this phase entirely if there are zero deferred items (`M == 0`).**

Apply selected deferred findings in the same detached worktree, not in a local PR branch.

After printing the Phase 5 summary, prompt:

```
{M} deferred item(s) are listed above. Apply any of them now in the worktree?
  - Numbers (e.g. "1,3,4") — apply those findings
  - "all"  — apply every finding that has a concrete Suggested fix
  - "none" — skip; remove the worktree
  - "keep" — skip but keep the worktree at {WT} for manual follow-up

Your choice:
```

Behavior by response:

### Numbers / "all" → fix loop

1. Run the Phase 3 clean-worktree gate with `START_HEAD` set to the most recent commit created by this run, or the initial `EXPECTED_HEAD` if no commit exists. If it passes, apply the selected items:
   - If it has a concrete `Suggested fix:` in its captured NEEDS REVIEW or Project review entry, apply that fix via the `Edit` tool inside `${WT}`.
   - If the fix requires a larger refactor or isn't concretely specified, **skip it** and note why (e.g. "#4 skipped — suggested fix is vague, apply manually"). Do not invent a fix.
2. After all selected edits: show `git diff` so the user can see what changed.
3. Prompt: `"Commit these {K} manual fixes? [y/N]"`.
   - **Decline** → leave changes unstaged in the worktree, set `FOLLOW_UP=keep`, and fall through to Phase 6 (which will preserve the worktree).
   - **Accept** → continue.
4. Verify and stage only the selected edits as in Phases 4a–4b. Commit via HEREDOC:
   ```
   git commit -m "$(cat <<'EOF'
   polish: apply {K} deferred fixes via /polish-pr

   Applied via interactive follow-up against {BASE_SHORT}..HEAD:
   - <short list of applied items, one per line>
   EOF
   )"
   ```
   Never `--no-verify`. If the hook fails, surface it and stop — do not bypass.
5. Record the new `FIX_COMMIT` and re-enter the Phase 4d push prompt. The push outcome (pushed / declined / failed) feeds Phase 6 exactly like an auto-fix commit.
6. After the follow-up commit settles, if any unactioned deferred items remain, offer the prompt one more time. Loop until the user answers "none" or "keep".

### "none" (or empty) → skip

Set `FOLLOW_UP=declined` and proceed to Phase 6. The user has explicitly waived all deferred items; the worktree is safe to remove (subject to push state).

### "keep" → skip but preserve

Set `FOLLOW_UP=keep` and proceed to Phase 6. Keep the worktree and print its path.

### Unparseable input

Re-prompt once with a clarification ("Enter numbers like `1,3`, or one of: all, none, keep."). On a second unparseable answer, default to `FOLLOW_UP=keep` — preserving work is always the safer default.

---

## Phase 6: Cleanup

The worktree holds work the user may still care about. Only remove it when (a) the work is durable on the remote, (b) there's nothing to do, or (c) the user explicitly opted into cleanup. Decide based on commits, push outcome, `FOLLOW_UP`, and `PROJECT_REVIEW_INCOMPLETE`. Incomplete project coverage takes precedence over the normal cleanup rows unless the user explicitly waived it:

| Prior state                                                            | Action |
|---|---|
| Project review incomplete AND cleanup not explicitly waived            | **Keep worktree** (+ incomplete-review reason and hints) |
| Nothing committed AND no deferred items AND project coverage complete   | Remove worktree |
| Nothing committed AND `FOLLOW_UP=declined`                             | Remove worktree |
| Nothing committed AND `FOLLOW_UP=keep`                                 | **Keep worktree** (+ hints) |
| Committed + pushed successfully AND `FOLLOW_UP != keep`                | Remove worktree |
| Committed + pushed successfully AND `FOLLOW_UP=keep`                   | **Keep worktree** (+ hints) |
| Commit exists but `PUSH_DECLINED` (auto-fix or manual follow-up)       | **Keep worktree** (+ hints) |
| Commit exists but push failed                                          | **Keep worktree** (+ hints + error) |
| Unexpected error before commit                                         | **Keep worktree** (+ reason and path) |

Even if the table says remove, require `WT` to be recorded as owned in Phase 1,
then use this check from the invoking clone. Report the path if keeping it or
if the check or removal fails.

```bash
(
  set -e
  head=$(git -C "$WT" rev-parse --verify HEAD)
  status=$(git -C "$WT" status --porcelain --untracked-files=all --ignored --ignore-submodules=none)
  test "$head" = "$EXPECTED_HEAD"
  test -z "$status"
  git worktree remove "$WT"
)
```

Print the PR URL once more at the end regardless.

---

## Important notes

- **Worktree isolation is non-negotiable.** Never run `/polish --fix` inside the user's current working tree — it would write changes the user didn't ask for. All edits happen in `${WT}`.
- **Behavior preservation is paramount.** `/polish --fix` already enforces this; do not add post-polish edits or "small cleanups" — if `/polish` didn't auto-fix it, neither should this command.
- **Never rewrite history.** Only the fast-forward, exact-lease push in Phase 4e is allowed.
- **No `--no-verify`.** If a pre-commit hook fails, surface the failure; don't bypass it.
- **Stage files by name.** Never `git add -A` — that would pick up stray artifacts.
- **Push requires explicit confirmation.** Even in auto-mode, always prompt. This is a visible action on a PR someone else may be watching.
- **Do not post PR comments.** The deferred list is printed locally only.
- **Do not run project tests/linters** except the profile-requested disposable merge verification defined by `polish-core`. CI handles the remaining checks; never run this verification in `${WT}` itself.
