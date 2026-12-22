---
name: review-prs
description: Review open PRs with no human comments — learns from past reviews and accumulates knowledge across runs
argument-hint: "[number of PRs to review, default 10]"
---

# PR Review Pipeline

You are reviewing open pull requests for the current repository that have not yet received human review comments. You will learn from existing review patterns, then produce detailed reviews saved to a local markdown file.

**Number of PRs to review**: $ARGUMENTS (default: 10 if not specified)

---

## Phase 0: Detect Repository & Preflight Checks

**Goal**: Identify the GitHub repository, verify auth, and check API quota.

### 0a: Verify GitHub Auth

Run: `gh auth status`
- If this fails, print this error and **STOP**:
  ```
  ERROR: GitHub CLI is not authenticated. Please run 'gh auth login' first.
  ```

### 0b: Detect Repository

1. Run: `gh repo view --json owner,name,url --jq '{owner: .owner.login, name: .name, url: .url}'`
2. If this fails, try: `git remote get-url origin` and parse `{OWNER}/{REPO}` from the URL (handles both SSH `git@github.com:owner/repo.git` and HTTPS `https://github.com/owner/repo.git` formats)
3. If both fail, print this error and **STOP** — do not proceed:
   ```
   ERROR: Could not detect a GitHub repository from the current directory.
   Please run this command from within a cloned GitHub repository.
   This command requires a GitHub-hosted repository (GitLab, Bitbucket, etc. are not supported).
   ```
4. Store these values for use in ALL subsequent phases:
   - `OWNER` — the repository owner (e.g., `kubernetes-sigs`)
   - `REPO` — the repository name (e.g., `headlamp`)
   - `REPO_URL` — the full GitHub URL (e.g., `https://github.com/kubernetes-sigs/headlamp`)
5. Read the shared [project-review contract](../skills/pr-closeout/references/project-review-contract.md). Resolve the private store using the verified base identity and applicable local profile/aliases. All subsequent `{OWNER}/{REPO}` store paths mean this resolved store, not a second current-slug directory.
   - Create a new store privately only after resolving its identity.
6. Print: **"Reviewing PRs for: {OWNER}/{REPO}"**

### 0c: Legacy Store Discovery

Do not automatically move legacy flat-path files. Follow the shared contract: leave them untouched, attribute only with verified local metadata, report ambiguity, and propose a separately approved migration. Alias lookup never moves files or creates a competing store.

### 0d: Rate Limit Check

Run: `gh api rate_limit --jq '.rate.remaining'`
- If remaining < 100, warn the user and set `RATE_LIMITED=true` — reduce all parallel agent batches to 2 instead of 5 for the rest of the run.
- If remaining < 20, warn the user and **STOP** — not enough quota to proceed.

---

## Phase 1: Load Persistent Learnings

**Goal**: Bootstrap from accumulated knowledge of previous review runs.

### 1a: Load Learnings

1. Read `~/.pi/pr-reviews/{OWNER}/{REPO}/learnings.md` (if it exists)
2. If it exists and has substantial content:
   - Note the review style guidance, common issues, and false positive patterns
   - Extract the **Previously Reviewed PRs** list — store as a set of PR numbers to skip. Also store any HEAD SHAs recorded alongside them (for re-review detection in Phase 4).
   - Check the "Review Style Guide" section: if it has **8+ bullet points** AND the "Last updated" date is **within the last 7 days**, set `SKIP_STYLE_LEARNING=true` (Phase 3 will be skipped entirely)
   - Otherwise, reduce the number of merged PRs studied in Phase 3 to 5
3. If it does not exist, proceed with full style learning

### 1b: Load Project Config (Optional)

Read `~/.pi/pr-reviews/{OWNER}/{REPO}/config.md` if it exists. This file contains user-defined review conventions that supplement the auto-detected checklist:
- Commit message format requirements
- License header expectations
- Additional checklist items specific to this project
- Known false positives / accepted patterns

If this file does not exist, proceed without it. You will suggest creating one in the final report.

---

## Phase 2: Detect Project Stack

**Goal**: identify the project's technology stack so the review checklist matches what's actually in the repo.

Read `references/review-prs-stack-checklist.md` in the `gambtho-skills` path from `pi list`. It contains:
- A detection table — files/markers that signal each language/framework/convention
- The universal review checklist (always include)
- Stack-specific checklists organized by language/framework
- The assembly procedure for composing the final checklist

Walk the detection table against the repo root. Assemble the final checklist as **universal items** plus each matched stack-specific section. Print the composed checklist so the user sees what will be checked, and pass it to each review agent in Phase 6.

---

## Phase 3: Learn Review Style

**Goal**: Understand how this project's maintainers give code review feedback.

**Skip condition**: If `SKIP_STYLE_LEARNING=true` (set in Phase 1 because learnings already have a mature style guide updated within 7 days), skip this entire phase and print: "Using existing review style guide from learnings (last updated: {date})."

1. Fetch the 15 most recently merged PRs that have review comments:
   ```bash
   gh pr list --state merged --limit 30 --json number,title,reviews,reviewDecision
   ```
   Filter to those that actually have reviews with comments (not just approvals).

2. Before dispatch, read and follow `references/subagent-collection.md` in the `gambtho-skills` path from `pi list`. For the top 15 with comments (or top 5 if learnings already exist), use sibling `subagent` calls with `subagent_type: rush` to fetch and analyze review comments. Give each call a self-contained `prompt`, a 3–5 word `description`, and `run_in_background: true`; issue up to 5 sibling calls at a time, or up to 2 sibling calls when `RATE_LIMITED=true`. Each subagent should fetch and analyze 3-5 PRs via:
   ```bash
   gh api repos/{OWNER}/{REPO}/pulls/{number}/reviews
   gh api repos/{OWNER}/{REPO}/pulls/{number}/comments
   ```
   Record every returned agent ID, then poll each with `get_subagent_result({ agent_id, wait: false })`.
   Each agent should return:
   - Common tone patterns (direct? gentle? question-based?)
   - Types of feedback given (bugs, style, architecture, testing, etc.)
   - Level of detail in comments
   - Whether reviewers suggest alternatives or just flag issues
   - Notable phrases or conventions used

3. Synthesize the collected findings into a brief **Review Style Guide** (5–10 bullets). If no results were collected, keep the existing guide if any and report style coverage as incomplete.

---

## Phase 4: Discover Unreviewed PRs

**Goal**: Find open PRs that need review attention.

### 4a: List and Filter Candidates

1. List up to 50 open PRs:
   ```
   gh pr list --state open --limit 50 --json number,title,author,createdAt,labels,body,headRefName,changedFiles,additions,deletions,isDraft,headRefOid
   ```
   Note: `headRefOid` is the HEAD SHA — needed for re-review detection. If the command returns 50 rows, say the list was capped at 50 before filtering.

2. **Immediately filter out** from the candidate list:
   - Draft PRs
   - PR numbers that appear in the "Previously Reviewed PRs" list from learnings (UNLESS the stored HEAD SHA differs from the current `headRefOid` — those go into a separate **"updated since last review"** list)

3. If 0 candidates remain after filtering (all PRs are drafts, already reviewed, or already have human comments), print a summary and **STOP** cleanly:
   ```
   No PRs to review among the {N} open PRs checked.
   {M} PRs were updated since last review — consider re-reviewing: #X, #Y, #Z
   ```

### 4b: Batch-Check for Human Comments

For the remaining candidates, check for human review activity. Use a **single GraphQL query** to batch-check all PRs at once instead of sequential API calls:

```
gh api graphql -f query='
  query {
    repository(owner: "{OWNER}", name: "{REPO}") {
      pr1: pullRequest(number: {n1}) {
        number
        reviews(first: 30, states: [COMMENTED, CHANGES_REQUESTED, APPROVED, DISMISSED]) {
          nodes { author { __typename } }
          pageInfo { hasNextPage }
        }
        comments(first: 30) {
          nodes { author { __typename } }
          pageInfo { hasNextPage }
        }
      }
      # Repeat the same fields under a distinct alias for each candidate.
    }
  }
'
```

Check for a non-null author whose `__typename` is not `Bot` in either connection. Inline comments are part of submitted reviews; `comments` here means conversation comments. If neither first page contains human activity but either connection has `hasNextPage: true`, use the REST fallback for that PR before deciding.

**Important**: GraphQL queries have a node limit. If there are more than 30 candidate PRs, split into batches of 30.

**Fallback**: If GraphQL fails or needs more pages, run these REST checks per affected PR (independent PRs can be checked in parallel):
```
gh api --paginate repos/{OWNER}/{REPO}/pulls/$pr/reviews --jq 'any(.[]; (.state == "COMMENTED" or .state == "CHANGES_REQUESTED" or .state == "APPROVED" or .state == "DISMISSED") and (.user.type != null and .user.type != "Bot"))'
gh api --paginate repos/{OWNER}/{REPO}/issues/$pr/comments --jq 'any(.[]; .user.type != null and .user.type != "Bot")'
```

Each REST page reports `true` if it contains human activity. Keep the PR as a candidate only if both checks succeed and no page reports `true`. Treat a failed check as unknown, not empty.

### 4c: Select and Categorize

1. Select the N most recent unreviewed PRs (where N is the argument, default 10)

2. For each selected PR, collect:
   - PR number, title, author, branch name
   - PR body/description
   - Linked issue numbers (parse from PR body: "Fixes #NNN", "Closes #NNN", "Resolves #NNN")
   - Changed file count, additions, deletions
   - List of changed file paths: `gh pr view {number} --json files --jq '.files[].path'`

3. Categorize each PR by size and type:
   - **Lockfile-only**: All changed files match `*lock*`, `*.lock`, `go.sum`, `*.sum` — review from diff only with the `rush` subagent
   - **Small** (< 100 lines changed): Review from diff only with the `rush` subagent
   - **Medium** (100–500 lines changed): Standard review with worktree and the read-oriented inspector
   - **Large** (500–1500 lines changed): Extended review with worktree and the `deep` subagent, focused on highest-impact files
   - **Very Large** (> 1500 lines changed): Summary and key concerns only with the `deep` subagent

4. If any PRs were detected as "updated since last review", include them at the end of the list (marked as re-reviews) if there is room within the N limit.

5. Print a summary table of the PRs that will be reviewed (including size category and subagent) and proceed.

6. **Pre-load file history for Medium and Large PRs.** This is the per-PR context for changed files — skip for Lockfile-only and Small (the overhead isn't worth it for trivial changes). For each Medium/Large PR, gather two signals per changed file, capped to avoid token bloat:

   **Git blame summary** (who last touched each file and when — flags files with high churn or single-author ownership). Run for the top 5 most-changed files per PR (by lines changed from `gh pr view --json files`):
   ```
   git log --follow --oneline -10 -- <file>
   ```

   **Prior review comments on these files** (what reviewers flagged before on the same code):
   ```
   gh api graphql -f query='
     query {
       repository(owner: "{OWNER}", name: "{REPO}") {
         pullRequests(states: MERGED, last: 20, orderBy: {field: UPDATED_AT, direction: DESC}) {
           nodes {
             number
             title
             reviews(first: 20) {
               nodes {
                 comments(first: 20) {
                   nodes {
                     path
                     body
                     author { login }
                   }
                 }
               }
             }
           }
         }
       }
     }
   '
   ```
   Filter results to comments whose `path` matches any file in the current PR's changed file list. Keep at most 5 comments per file (most recent). Discard bot comments.

   Store as `FILE_HISTORY[{pr_number}]` — a map of file path → `{ recent_commits: [...], prior_review_comments: [...] }`. Phase 6 passes this to each review agent.

---

## Phase 5: Set Up Worktrees

**Goal**: Create isolated checkouts so multiple agents can review different PRs simultaneously.

### 5a: Report existing directories and reserve a new one

With `OWNER` and `REPO` from Phase 0, run:
```bash
TMP_ROOT=${TMPDIR:-/tmp}
roots=("$TMP_ROOT")
if [ "$TMP_ROOT" != /tmp ]; then roots+=(/tmp); fi
for root in "${roots[@]}"; do
  for dir in "$root/pr-reviews-$OWNER-$REPO"-*; do
    if [ -e "$dir" ] || [ -L "$dir" ]; then printf 'Leaving existing directory: %s\n' "$dir"; fi
  done
done
RUN_DIR=$(mktemp -d "$TMP_ROOT/pr-reviews-$OWNER-$REPO-XXXXXXXX")
```
Matches may be active or belong to another clone. Never remove them. Stop if allocation fails.

### 5b: Create Worktrees

1. For each **Medium** or **Large** PR, create a detached worktree under `RUN_DIR`.
   With `PR_NUMBER` set to the selected number, run from the invoking clone:
   ```bash
   WT="$RUN_DIR/pr-$PR_NUMBER"
   git worktree add --detach "$WT" &&
     REVIEW_HEAD=$(git -C "$WT" rev-parse HEAD) &&
     git -C "$WT" fetch --no-tags "$REPO_URL" "refs/pull/$PR_NUMBER/head" &&
     git -C "$WT" checkout --no-overwrite-ignore --detach FETCH_HEAD &&
     REVIEW_HEAD=$(git -C "$WT" rev-parse HEAD)
   ```
   Record the path as owned only if `git worktree add` succeeds, with its
   `REVIEW_HEAD` (if known).

2. If setup fails, remove the worktree only if it was recorded as owned (as in
   Phase 7c). Add the PR to the **skipped list** with the reason and continue.

3. **Small**, **Lockfile-only**, and **Very Large** PRs do NOT need worktrees — they will be reviewed from the diff alone.

4. Print which worktrees were created and which PRs were skipped (if any).

---

## Phase 6: Parallel Review

**Goal**: Deep code review of each PR using parallel agents.

Select the **`subagent_type` per PR based on size category**; the named agent centrally controls the corresponding model and thinking level:

| Size Category | `subagent_type` | Rationale |
|---------------|-----------------|-----------|
| Lockfile-only | `rush` | Trivial changes, just check version sanity |
| Small | `rush` | Fast and sufficient for small diffs |
| Medium | `inspector` | Standard reasoning with read-oriented tool restrictions |
| Large | `deep` | Needs careful analysis of impactful files |
| Very Large | `deep` | Summary-only mode with deeper reasoning |

Before invoking `subagent`, partition the selected PRs into `rush`, `inspector` and `deep` groups according to this table. Preserve the selected PR order within each group. For each PR, issue one sibling call with a self-contained `prompt`, a 3–5 word `description`, the group's `subagent_type`, and `run_in_background: true`. Process up to 5 sibling calls per group at a time, or up to 2 sibling calls when `RATE_LIMITED=true`; never mix PRs requiring different `subagent_type` values in the same dispatch group. Record every returned agent ID and poll each with `get_subagent_result({ agent_id, wait: false })`.

**Collection budget**: Before dispatch, read and follow `references/subagent-collection.md` in the `gambtho-skills` path from `pi list`. At each batch deadline, mark PRs with unfinished results as "review incomplete — result not collected by the deadline".

### Agent Prompt Template

For each PR, provide the agent with:

1. **PR metadata**: number, title, author, description, linked issue content
2. **The diff**: obtained via `gh pr diff {number}`
   - **Diff size limit**: If the diff exceeds 3000 lines, truncate it to the most impactful files. Exclude test files, generated files, lockfiles, and vendor directories. Tell the agent which files were omitted and their line counts.
3. **The worktree path**: so the agent can read full file context (Medium/Large PRs only)
4. **The review style guide** from Phase 3 (or learnings)
5. **The full review checklist**: Universal + Stack-Specific + Project Config items
6. **Any relevant learnings** about this author or common issues
7. **Size category and re-review flag**: so the agent knows whether to do a full review, summary, or focused delta review
8. **Available file history** from Phase 4c step 6 (Medium/Large only): pass the recent commit logs and prior review comments that were collected. Instruct the agent: "If a prior review comment on a file is still relevant to the current diff (same area, same pattern), flag it as a recurring issue. If the recent commit log shows high churn on a file, note it as a stability concern."

### Specialized Agent Augmentation (Medium, Large and Very Large PRs)

For PRs in the **Medium**, **Large**, or **Very Large** size categories, assign the primary review subagent the relevant specialist perspectives below. Do not ask a subagent to recursively dispatch more agents.

| Review perspective | When to use |
|----------------|-------------|
| Silent failure hunter | PR touches error handling, catch blocks, or fallback logic |
| Comment analyzer | PR adds or modifies comments/docstrings |
| Type design analyzer | PR introduces new types, interfaces, or structs |
| Code reviewer | Always — catches bugs and security issues with confidence filtering |

**Instructions for review subagents:**
- Apply only specialist perspectives relevant to the PR's changes.
- Merge those perspectives into one findings list using the same `[Severity|Confidence]` format.
- Deduplicate overlapping findings and keep the more detailed evidence.
- Do not apply specialist augmentation for **Lockfile-only** or **Small** PRs.

### Agent Output Format

Each agent must return its findings in this EXACT format:

```
PR_NUMBER: {number}
PR_TITLE: {title}
AUTHOR: {author}
FILES_CHANGED: {count}
SIZE_CATEGORY: {Lockfile-only|Small|Medium|Large|Very Large}
RE_REVIEW: {yes|no}
VERDICT: APPROVE | REQUEST_CHANGES | NEEDS_DISCUSSION

FINDINGS:
- [Critical|HIGH] {file}:{line} — {description of issue}
- [Critical|MEDIUM] {file}:{line} — {description of issue}
- [Warning|HIGH] {file}:{line} — {description of issue}
- [Warning|MEDIUM] {file}:{line} — {description of issue}
- [Warning|LOW] {file}:{line} — {description of issue}
- [Suggestion|MEDIUM] {description}
- [Suggestion|LOW] {description}
- [Positive] {description of something done well}

SUMMARY:
{2-3 sentence overall assessment}

LEARNINGS:
{Any new observations about this author's patterns, recurring issues, or project conventions discovered}
```

**Finding format**: `[Severity|Confidence]` where:
- **Severity**: Critical, Warning, Suggestion, Positive
- **Confidence**: HIGH (certain issue), MEDIUM (likely issue, worth checking), LOW (possible concern, reviewer discretion)

---

## Phase 7: Compile Report, Update Learnings & Clean Up

**Goal**: Produce the final review report and persist knowledge for future runs.

### 7a: Compile Report

Create `~/.pi/pr-reviews/{OWNER}/{REPO}/review-{YYYY-MM-DD}.md` (if a file with today's date exists, append a counter: `review-{date}-2.md`).

Use this structure:

```markdown
# PR Review Report — {date}

**Repository**: {OWNER}/{REPO}
**Reviewed by**: AI PR Review Agent
**PRs Reviewed**: {count} ({skipped} skipped, {incomplete} incomplete)
**Review Style**: Based on analysis of {N} recent merged PR reviews (or "from accumulated learnings" if Phase 3 was skipped)

## Review Style Reference
{5-10 bullet points summarizing the learned review voice}

## Detected Stack
{List of detected technologies and frameworks that informed the checklist}

---

## PR #{number}: {title}
**Author**: @{author} | **Branch**: {branch} | **Files Changed**: {count} | **+{additions} / -{deletions}**
**Size Category**: {Lockfile-only|Small|Medium|Large|Very Large}
**Re-review**: {Yes — updated since last review on {date} | No}
**Description**: {first 2-3 sentences of PR body}
**Linked Issue**: #{issue_number} (if any)
**Link**: {REPO_URL}/pull/{number}

### Verdict: {APPROVE / REQUEST_CHANGES / NEEDS_DISCUSSION}

### Findings
- **[Critical|HIGH]** `{file}:{line}` — {description}
- **[Warning|MEDIUM]** `{file}:{line}` — {description}
- **[Suggestion|LOW]** {description}
- **[Positive]** {description of something done well}

### Summary
{2-3 sentence assessment}

---

(repeat for each PR)

## Skipped PRs
(if any PRs were skipped due to worktree failures or agent timeouts)
- PR #{number}: {reason}

## Statistics
- **Total PRs Reviewed**: {count}
- **Verdicts**: {N} APPROVE, {N} REQUEST_CHANGES, {N} NEEDS_DISCUSSION
- **Findings by Severity**: {N} Critical, {N} Warning, {N} Suggestion, {N} Positive
- **High-Confidence Issues**: {N}
- **Top Issue Categories**: {ranked list of most common issue types}
- **Size Distribution**: {N} Lockfile-only, {N} Small, {N} Medium, {N} Large, {N} Very Large
- **Subagents Used**: {N} rush, {N} inspector, {N} deep (count actual calls, not candidates skipped before dispatch)

## Trend Comparison
(if previous session data exists in learnings)
- {metric} changed from {old} to {new} (e.g., "Commit message violations: 50% → 30%")

## Aggregate Observations
{Cross-PR patterns noticed — e.g., "3 of 10 PRs missing test coverage for new features"}
```

If no project config file exists, append:

```markdown
## Suggestion: Create a Project Config

No project-specific review config was found. You can create one at:
`~/.pi/pr-reviews/{OWNER}/{REPO}/config.md`

This lets you define:
- Commit message format requirements
- License header expectations
- Additional project-specific checklist items
- Known false positives / accepted patterns

See the learnings file for auto-discovered conventions so far.
```

### 7b: Update Learnings

Return exact evidence-linked learning candidates to the coordinator; only the coordinator
writes profiles and commits/pushes them with plain Git. With no coordinator, give the
candidates to the human to designate one and report maintenance pending. Batch review
is not implicit coordinator authority. Do not load the coordinator's maintenance
procedure or publish store files from this workflow.

Every proposed guidance entry in any section uses this required candidate format:

```markdown
- Candidate: {exact proposed text}
  Repository: {OWNER}/{REPO}; Source URL: {attributable maintainer/review URL}; Date: {date}
  Applicability: {scope}; Verification/disposition: {evidence/result and status, or pending}
```

Keep document metadata and aggregate/session bookkeeping in the structure below;
they are not individual guidance candidates.

```markdown
# PR Review Learnings — {OWNER}/{REPO}

*Last updated: {date}*

## Review Style Guide
{Synthesized guidance on tone, level of detail, and priorities — updated with any new observations}

## Detected Stack
{Technologies and frameworks detected in this project, for reference}

## Common Issues
{Patterns seen across multiple review sessions. Each entry should note how often it occurs.}
- {issue description} (seen in N/M PRs reviewed)

## False Positives / Project Conventions
{Things that look wrong but are accepted patterns in this project.}
- {pattern}: {why it's actually fine}

## Author Notes
{Per-author observations — only note patterns seen across 2+ PRs from the same author.}
- @{username}: {tendency}

## Previously Reviewed PRs
{Keep only the most recent 100 entries. If the list exceeds 100, remove the oldest entries.}
{Each entry includes the HEAD SHA for re-review detection.}
- #{number} — {date} — {headRefOid} — {title}

## Session Log
### {date}
- Reviewed {N} PRs: #{n1}, #{n2}, ...
- Subagents used: {N} rush, {N} inspector, {N} deep (same actual call counts as the summary)
- Skipped: {N} (reasons)
- New observations: {brief notes on anything new learned this session}
- Trend vs last session: {any notable changes in issue rates}
```

**Feedback handoff:** Suggest recurring verified patterns or explicit maintainer
guidance for the coordinator to promote to `review.md`. Preserve evidence, accepted
patterns and false positives in the candidate learnings. Bot suggestions alone are
not policy. Summarize pending items; do not write profiles, edit tracked guidance or
publish new comments without separate authority.

### 7c: Clean Up Worktrees

From the invoking clone, remove only the paths recorded as owned in Phase 5b
that have not already been removed. Do not rediscover paths by globbing.
For each such `WT`, using its recorded `REVIEW_HEAD`, run:
```bash
(
  set -e
  head=$(git -C "$WT" rev-parse --verify HEAD)
  status=$(git -C "$WT" status --porcelain --untracked-files=all --ignored --ignore-submodules=none)
  test "$head" = "$REVIEW_HEAD"
  test -z "$status"
  git worktree remove "$WT"
)
```
Then remove this run's directory if empty:
```bash
rmdir "$RUN_DIR"
```
Do not force removal or recurse into a nonempty directory. Report paths that
could not be removed; confirm cleanup only if it succeeded.

---

## Important Notes

- Do NOT post comments to GitHub. All output is local only.
- Do NOT run builds, tests, or linters — assume CI handles that separately.
- Use `gh` for all GitHub interactions, never web fetch.
- **Shell escaping**: Never use `!=` in jq filters inside bash command substitutions. Always use `select(.field == "value" | not)` instead of `select(.field != "value")` to avoid zsh/bash history expansion issues with `!` inside `$()`.
- When reviewing, focus on issues a senior engineer would flag. Skip pedantic nitpicks.
- Always include positive findings — balanced reviews are more useful.
- If a PR is Very Large (>1500 lines), provide summary and key concerns only.
- If a linked issue exists, verify the PR actually addresses it — misalignment is a common problem.
- If CONTRIBUTING.md, CLAUDE.md, or AGENTS.md exist in the repo, treat their guidelines as authoritative for checklist items they cover.
