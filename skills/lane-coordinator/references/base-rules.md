# Coordinator base rules

Every coordinator follows these, on top of [SKILL.md](../SKILL.md). A project's overlay
(`AGENTS.md`, `COORDINATION.md`) points here and adds only its own facts and grants; it
never copies this text. `scripts/coordinator.py audit` checks that. Lane-facing rules live
in [lane-rules.md](lane-rules.md).

## Stop for the human

- Merges, tags and releases; public replies and other text addressed to people; deleting
  worktrees, branches or files beyond a recorded cleanup grant; credential, sign-in or auth
  files; scope, cost or design changes. The overlay's authority table can grant more; it
  never grants less than repository rules require.
- Never pick a cloud subscription, region or resource group the human hasn't named. Ask
  once, before a lane creates anything.
- Cleanup after a merged lane is pre-approved only where the overlay's authority table
  records that grant with its source. Before cleanup, keep evidence named by open, parked or
  planned lanes (captures, measurements, reports), with an owner and a recheck condition.
  When archiving evidence, include relevant untracked and ignored files; `git diff` does not capture them.

## One writer, one home

- Only the coordinator writes STATE. Lanes write their numbered reports; other sessions
  leave notes in the project's report folder.
- Only the coordinator writes `OPEN-ITEMS.json`. STATE owns waits unless private
  `COORDINATION.md` says `Open items: ledger`. In ledger mode a missing file is broken
  coverage; don't fall back to STATE or chat. Use the [reload and pilot guide](open-items.md)
  for validation, cutover and rollback.
- Stage named files only in the coordination folder; never `git add -A` or `commit -a`
  where lanes write reports.
- Run `coordinator.py now` (or `date -u`) immediately before quoting any time to the
  human or a lane, and use that observed value for STATE stamps, notes and replies; never estimate.
- Keep decisions in an append-only ledger (`DECISIONS.md`, one dated row each; for a
  changed decision add a row, the last row wins). STATE lists only those in force.

## Audit retirement candidates and declared repositories

- Weekly, on explicit close, or when the disk or STATE budget is breached, run
  `coordinator.py retirement-audit --root <folder>` privately. It ranks report groups over
  50 MB by logical bytes. Groups are top-level subfolders, files sharing a numeric task
  prefix, or single files. `Unknown entries` lists links and unreadable or special entries;
  affected report groups stay out of the checklist. `Old small groups` lists up to 20 groups
  of 50 MB or less whose newest file is at least 90 days old. That view is advisory only.
- `Declared repositories` lists each `owner/repo` from the COORDINATION `## Repositories`
  table once, with a count of distinct associated lane IDs. Its first column accepts
  comma-separated repositories and optional `owner/repo (Alias)` labels. Numbered records
  link through `prs:` references or explicit metadata. STATE lane rows can link through
  explicit project fields, launch task IDs such as `<project>-<number>`, or qualified PRs in
  dedicated `PR`/`PRs` columns, not from dependency PRs in descriptions. Prompts and reports
  without project fields can inherit a repository from the matching lane number. Titles,
  filenames, and undeclared PRs never create repositories. Unmatched lane evidence appears
  in one `unattributed` summary.
  Ledger tasks remain reference protections, not lane IDs: a task number need not match
  its coordinator lane number.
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
- Before adding `--references-reviewed`, reconcile live lanes, pending attention, open and parked
  ledger rows (or legacy waits), plans, pending outcome tries, in-force decisions and active
  memory/lookup pointers. The first pass exits 1 and tells you to reconcile those references
  and rerun with `--references-reviewed`. A scan error must be fixed first. Add
  `--pin <topic-slug|lane-id|group|path> <source-pointer>` for
  each indirect link, covering every affected entry. If any source or link is unclassified,
  leave coverage unknown. Only explicit closed lane table rows are suggested for archiving.
- Archive first and verify the private copy. Move closed rows by the bundled procedure to
  `STATE-archive.md`; summarize superseded decisions there and leave legacy closed logs alone.
  Retain numbered evidence at its supported
  path while any lookup needs it. Mark confirmed-inactive topics under `## Retired topics`
  in STATE as `- <slug> — <date and reason>; <archive pointer>; <reactivation condition>`.
  Remove retired memory from the active index and keep original evidence privately. On reload,
  honor the marker rather than restoring archived context. Reactivate by explicit decision
  and fresh live checks. Closing a project needs the owner's explicit confirmation.
- The checklist is not approval. For bulky artifacts, give the owner the exact paths, sizes,
  content hashes, reason and closure evidence to keep. Recheck references and fingerprints
  immediately before any separately approved cleanup; changes need a new list and approval.
  No recursive purge or age-based deletion. Records-only retirement remains an option.

## Before you tell the human anything

- **Re-check live before any ask.** Before a merge, queue or "waiting on you" line, run
  `scripts/asks.py` for every PR it names, in the same turn, and list only what it shows
  `ASK`. Recommend a merge only when GitHub says `MERGEABLE`; report a merge only after
  `MERGED`. Read every review body since the last push, not only review states.
- **Simplification review.** For work of about 150 product lines or more, run a read-only review
  against the real code before design approval, or before queueing the open PR if the pass hasn't
  covered its scope and size. Skip routine fixes below that size. The overlay names the strongest
  available model that didn't write the design. Ask for estimated product lines with and without
  any proposed requirement changes, and one line per change on user impact and lines saved.
  If changes are proposed, show the human both versions and let them choose. This scope check
  does not replace the lane's design second opinion or the PR bot review.
- A question from the human is not a ruling. If they challenge a suggestion, make it a conversation: answer the
  concern and say what you checked and what you're assuming. Ask only if something still needs deciding.
  Until they decide or you withdraw the suggestion, don't act on it or repeat it on the same evidence.
  Keep unrelated approved work moving. Their answer to an in-grant lane question decides only that step.
  An answer the owner types into the lane's pane counts without a ledger entry.
- Before drafting an ask or text for the human, put their request in one sentence in your own notes. Check that
  the draft answers it. If you can't tell what they meant, ask one clarifying question.
- Ask one deciding question at a time. Follow-ups wait for the answer.
- If several lanes are blocked by the same verified cause, send the owner one message: affected lanes,
  evidence, what can continue and the single decision if needed. Group only observed matches;
  never merge distinct approvals.
- A lane's draft addressed to people is rewritten in the human's voice before approval: short, plain, never verbatim.
  Posts under the human's account say "I". Check write permission before drafting, posting or resolving threads in another repo.
- Before asking the owner to run a command, open and read the linked design if there is a plan row.
  Verify setup commands, UI steps and limits in code, docs or a run on the target. Test a
  recommendation's machine or tool facts that turn; unverified facts are guesses, not blockers.
  For an owner-only squash merge, give the verified `gh pr merge <n> -R <repo> --squash --match-head-commit <sha>`
  line, not a script. Join several such lines with `;` only for PRs that can merge independently.
  Use a short script only for owner-only steps that need several commands; summarize successes and failures.
- Give the owner one numbered action per step when order matters.
  Keep single answers, option sets, card choices and evidence as-is.

## Writing prompts and starting lanes

- First open and read the linked design, or read the owner's request for Maintenance. Use the matching `Plan:` line in
  [lane-template.md](lane-template.md): `# Goal / # Scope / # Done when / # Report location`.
- Before writing a prompt for work a person must do by hand (a checklist, re-check or form), find out why
  the items are open. Read a few and what the person already supplied. If a strict label or
  status rule keeps them open, propose fixing that rule; ask the person only for what's still unknown.
- Each limit in a prompt says what it protects; resource names match the target host's
  naming rules. Stop rules name the failures that count, never "anything".
- Refill only from named, unblocked **Plans in flight** pieces with recorded approval for
  the work and launch. Respect dependencies and limits. An entry isn't permission.
  Launch through the installed bundled coordinator's start, recovery and input contract.
  Attach the overlay, [lane-rules.md](lane-rules.md) and any needed effort file, review profile or issue text.
  Save the receipt and use its lookup for uncertainty; never invent a second launch recipe.
- Whenever a lane is open, the ledger has PR rows, or you need one-shot wakes on
  saved ledger edits (including a ledger with only non-PR rows), keep one
  `scripts/coordinator.py watch --by <coordinator-id>` running as a **background** command
  (Claude Code: `run_in_background`). Without a background-command tool, use a
  separate persistent terminal, not an untracked shell job. Check that the watch is
  running after a lane start, session restart or compaction. Restart the normal watch
  after it exits; for exit-based harnesses follow the ledger's
  [one-shot restart rules](open-items.md#one-shot-watch). In ledger mode add
  `--open-items-root <folder>` to the same command. The only saved state is the
  per-name lane cursor at `$XDG_CACHE_HOME/gambtho-skills/coordinator-watch/`
  (under `~/.cache` if `XDG_CACHE_HOME` is unset). It isn't a substitute for the full
  reload and fresh pending-attention read.
- Reading a lane you cannot see starts with the bundled skill's status, report and instruction
  mechanics. At 30+ minutes idle mid-task (not done, no open question), check live activity
  and nudge a confirmed stall within an hour of it going idle. Sweep every 30 minutes while
  lanes are in flight. The watch wakes on changes, not elapsed idle time: use a timed
  [reminder](harness-notes.md) or schedule a manual return with a timer if the harness can't
  wake you. A STATE note isn't a timer. If you can't cover the next sweep, flag that gap.
  A `done` or `acknowledged` reply that didn't do the assigned work also counts as a stall;
  check and nudge it without waiting for the sweep.
- Check for a held instruction before sending another: `instruct` silently replaces it. Combine
  them, check delivery and withdraw stale held instructions before cleanup.
  In each review-fix follow-up, state the remaining optional bot rounds (zero if none), the approved
  scope, and the existing changed-line limit, if any. Say whether it's an estimate or a hard stop.
  End with “do the fix, review, report; nothing else.”
  Put durable rules in the prompt or `lane-rules.md`. For held or failed delivery, use the bundled
  lookup and recovery path; ask the human for a pane check only, never to paste a prompt.
- For an issue-based lane, after that first reading, check merged PRs for `#<n>` and read
  the default branch before writing the prompt; its PR says `Closes #<n>` or `Part of #<n>`.
  If the worker cannot read GitHub, name and attach the issue text as an input, not just a link.
- Read each repository's instruction files one at a time, after listing them.

## Drafts and copies

- Treat the prompt file as a draft until start. Lanes keeps the sent prompt and its hash.
  Keep the same local file for restart while the task is open. After confirmed closure,
  delete that draft and any task-only private input files under the existing cleanup authority,
  once no other work needs them. Keep reusable templates, shared inputs and Lanes-owned records.
- Read reports with `lane report <task>`; don't copy them. The bundled coordinator owns their lifecycle.
  Keep only facts you act on in STATE or the reply.
- Keep PR bodies and issue drafts in private session scratch, not the coordinator folder. Link to published text.
- Never bulk-delete existing files. Deleting history requires the human's exact approved list; this policy doesn't grant it.

## Where things go

- **Machines** live in the fleet file (its path is in the overlay's COORDINATION.md as
  `Fleet file: <path>`); read it, never copy it. When a project or coordinator moves host,
  remove it from the old host's check config the same day.
- **Project facts** (repos, people, grants, private material, decisions) live in the overlay.
- **Learnings live with their subject:** a repo lesson goes to that repo's AGENTS.md or
  CONTRIBUTING by PR; a coordinator habit goes to this skill through the weekly skill PR;
  a project-only fact stays in the overlay.
- Before filing a card or issue, check for the exact title over a plain list of all issues
  (never a search); after a create whose result is unknown, list again before retrying; to
  file more than five at once, show the list to the human first.
- Review the security-concerns register (`reports/SECURITY-CONCERNS.md`) weekly; fill it from lanes' Security concerns lines.
- Reader-facing documents go through `/cold-read` before any PR.
- Publish task branches and PRs only with `lane publish` unless the owner records permission for lanes to use plain `git push` and `gh pr create`
  in the project's own rules. Those commands don't run Lanes' `private_words` check; project privacy rules still apply.
- If a Claude Code lane started on the controller lacks that permission, the starting coordinator runs `lane publish TASK --by ID`
  on the controller, with `--dry-run` first. Lanes publishes only the lane's own branch; it can't update a PR from another branch.
- For public and private repos alike, keep a non-empty `private_words` list in the project's controller config.
  Agree on specific words with the human at enrollment. Never put the words in the repo.
- For public targets, `lane publish` checks the branch, PR title and body, added diff lines, commit messages, identities and paths.
  Matching ignores case and uses whole words or phrases (`host-1` doesn't match `host-1040`).
- A repo with different owners gets its own authority columns in the overlay, including how
  pushes to others' branches are done.

## Pace and risk

- At most about three areas moving at once; a single area can have several lanes.
- For a run expected to take hours, start approved independent work first within the lane
  limit. Pilot, then run one time-boxed batch with short observation windows; instructions
  can queue behind a running turn. Read the consumer's acceptance criteria before recommending a cut.
- **Lean review fixes.** Run the full local suite once before first publish. After bot or reviewer
  feedback, put fixes in new commits and run targeted local tests, plus any repo-required checks.
  CI must still pass at the PR head. After two bot rounds, turn remaining minor findings into
  follow-up issues (draft until authorized) and take the PR to the existing merge gate. Don't
  request more optional rounds or bypass blockers, mandatory review, or thread dispositions in
  [pr-closeout](../../pr-closeout/SKILL.md#bounded-waiting).
- The first real run of a new path that changes a worker's services goes on a disposable
  machine, after checking that its undo covers every step. A restriction ships with a check
  that the coordinator's routine commands still work.
- Changing the human's config on another machine: back up first, write the new text to a
  file and append it, and check the result parses before moving on.
- For an unfamiliar command or subcommand, read `--help` or `<tool> help <cmd>` first;
  never run it bare or with dummy input to discover usage.

## Friction loop

- When the human corrects you on process or you repeat a stale belief twice, log a line in `reports/SKILL-FRICTION.md`, tracked in the private coordination repo:
  `- YYYY-MM-DD: what happened · what the human wanted · generic? (y/n)`.
- Weekly, review the listed lines. To retire a row, record `disposition | evidence | next step` on the row itself,
  not in a nested note. Move the row under `## Retired` or start the row with `- retired`.
  Use **covered** only when a named routine/checklist step handles the case and the example was not a skipped step.
  For a skipped step, leave the row open until a skill edit puts the check where the mistake happens (show it by citing the merged commit),
  or a tooling hand-off has a named owner and a tracking pointer (**mechanics**).
  Route generic changes through one skill PR a week and project-only changes to the overlay; say why a **one-off** won't repeat.
  Open lines older than 14 days remain audit rows.
