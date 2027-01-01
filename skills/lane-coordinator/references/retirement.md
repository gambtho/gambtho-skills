# Retirement audit details

Read this when running `coordinator.py retirement-audit`. Follow the
[base rules for retirement](base-rules.md#audit-retirement-candidates-and-declared-repositories)
for when to run it, reference review and cleanup approval.

- The audit ranks report groups over 50 MB by logical bytes. Groups are top-level
  subfolders, files sharing a numeric task prefix, or single files. `Unknown entries`
  lists links and unreadable or special entries; affected report groups stay out of the
  checklist. `Old small groups` lists up to 20 groups of 50 MB or less whose newest file
  is at least 90 days old. That view is advisory only.
- `Declared repositories` lists each `owner/repo` from the COORDINATION `## Repositories`
  table once, with a count of distinct associated lane IDs. Like the weekly review-store
  check, it accepts `Repo`, `Repository` or `Repositories` as the first column, with
  comma-separated repositories and optional `owner/repo (Alias)` labels. Both checks
  report malformed entries by line and still use valid entries. Numbered records
  link through `prs:` references or explicit metadata. STATE lane rows can link through
  explicit project fields, launch task IDs such as `<project>-<number>`, or qualified PRs in
  dedicated `PR`/`PRs` columns, not from dependency PRs in descriptions. Prompts and reports
  without project fields can inherit a repository from the matching lane number. Titles,
  filenames, and undeclared PRs never create repositories. Unmatched lane evidence appears
  in one `unattributed` summary.
- Bounded, first-parent Git history supplements lane counts, including lanes no longer on
  disk. If history or numbered report entries cannot be checked completely, lane counts and
  the unattributed total are `not checked` with the reason. The activity column shows the latest lane PR and its UTC date, using the newest of its
  opening, update and merge times on GitHub. It matches qualified PR references in
  numbered lane records, readiness evidence and dedicated PR columns in STATE lane rows.
  It also matches same-repo lane branches recorded at launch or named for a STATE task ID
  that identifies one declared repository, including branches with dashed UUID suffixes.
  A numbered `*-evidence.json` supplies PR evidence only if it has a top-level `evidence`
  object. Other JSON artifacts with that suffix don't affect activity. Malformed records
  with that shape leave activity `not checked` for the affected repository, or for all
  repositories when their scope is unknown.
  A bare `#123` in a lane row or note is checked only in the current STATE snapshot.
  The PR's same-repo branch must agree with the task ID on that line. If a repository
  exceeds 4,096 distinct bare-number and task pairs, only its activity is `not checked`;
  lane counts and other repositories are unaffected. An unknown head repository prevents
  dating if that branch could be the latest lane PR and no explicit PR reference confirms it.
  Folder commits and unrelated forks do not establish lane PR activity.
  Repositories are inactive at 30 days without lane PR activity by default (override with
  `--repo-idle-days`). They are advisory candidates after reference review, never approval
  checklist items. No matching PR is not evidence of inactivity.
- The audit makes at most 20 read-only `gh` API calls total, one per declared repository,
  in sorted order. It checks up to 100 PRs per call, all states, newest updates first,
  with a 5-second per-call and 45-second total PR-read budget. It reports `not checked`
  when it can't establish the latest lane PR, including missing sign-in, network trouble,
  or a limit that prevents a result. No GitHub or coordinator files are changed.
  Empty sections distinguish `none found` from `not checked`.
- Use `--topic <slug> <YYYY-MM-DD> <source-pointer>` to give the date of a manual topic's
  last substantive work, not its file mtime. At 90 days it can be considered, not retired by
  age alone. This is independent of the declared repositories inventory. Explicit project
  metadata in a numbered report can link its lane's references to a manual topic. An
  incomplete report scan preserves known holds and leaves otherwise unheld topics
  `not checked` when it can't rule out other such links.
