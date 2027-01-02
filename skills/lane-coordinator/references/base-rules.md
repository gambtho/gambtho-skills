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

- Only the coordinator writes STATE, the one home for waits. Lanes write their numbered
  reports; other sessions leave notes in the project's report folder.
- Stage named files only in the coordination folder; never `git add -A` or `commit -a`
  where lanes write reports.
- Run `coordinator.py now` (or `date -u`) immediately before quoting any time to the
  human or a lane, and use that observed value for STATE stamps, notes and replies; never estimate.
- Keep decisions in an append-only ledger (`DECISIONS.md`, one dated row each; for a
  changed decision add a row, the last row wins). STATE lists only those in force.

## Reload before acting

On the first turn, after restart or compaction, and whenever you're unsure a reload
finished, rebuild the active set before the next coordination action. Use a
post-compaction callback only if the harness supports it. Otherwise do this on the first
summarized turn, even if the summary says nothing changed.

1. Read project identity, `AGENTS.md`, `COORDINATION.md`, and `STATE.md`. Refresh live
   lane state using the bundled coordinator skill. Recover waits, goals, outcomes
   (including pending tries), plans and in-force decisions from STATE.
2. Read pending attention from scratch, without `--cursor`:
   `lane wait --attention --by <coordinator-id> --timeout 0 --json`. Use the coordinator
   name from the `--by` value in the project's lane launch records. If the controller
   can't be read, mark attention coverage unknown. Look up exact cards, reports and uncertain starts.
   Pickup doesn't resolve a wait, and a missing card doesn't either. A replacement card
   hash is a different decision target. Read `STATE-archive.md` or legacy history only
   for a lookup or closure reconciliation.
3. Recheck exact evidence before acting. Don't restore approvals from a summary.
   A changed PR head needs new checks. Queued and merged describe lifecycle, not
   readiness. For PR asks, follow [the live checks below](#before-you-tell-the-human-anything).

## Audit retirement candidates and declared repositories

- Weekly, on explicit close, or when the disk or STATE budget is breached, run
  `coordinator.py retirement-audit --root <folder>` privately. Read the [audit details](retirement.md) first.
  Limits or incomplete evidence are reasons to stop rather than guess about affected entries.
  Never clean up from an advisory list.
- Before adding `--references-reviewed`, reconcile live lanes, pending attention, open and parked
  waits in STATE, plans, pending outcome tries, in-force decisions and active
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
- Before asking someone to do work by hand (including in a prompt) or saying their data, credentials
  or setup are wrong, check the source that could prove you wrong and name it when you speak up.
  For manual work, read the code to see what it already does. For a checklist, re-check or form, find out why
  items are open: read a few and what the person already supplied. If a strict label or status rule keeps them
  open, propose fixing it; ask only for what's still unknown. For wrong data, compare the actual values on both sides.
  For a dead credential, try a second request format or read the provider's docs. For old or odd behavior, read the decision log.
  Before asking the owner to run a command, read the linked design if there is a plan row.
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
- Each limit in a prompt says what it protects; resource names match the target host's
  naming rules. Stop rules name the failures that count, never "anything".
- Refill only from named, unblocked **Plans in flight** pieces with recorded approval for
  the work and launch. Respect dependencies and limits. An entry isn't permission.
  Launch through the installed bundled coordinator's start, recovery and input contract.
  Attach the overlay, [lane-rules.md](lane-rules.md) and any needed effort file, review profile or issue text.
  Save the receipt and use its lookup for uncertainty; never invent a second launch recipe.
- Whenever a lane is open, keep one `scripts/coordinator.py watch --by <coordinator-id>`
  running as a **background** command (Claude Code: `run_in_background`). Without a
  background-command tool, use a separate persistent terminal, not an untracked shell job.
  Check that the watch is running after a lane start, session restart or compaction.
  It exits on an actionable lane change, failure or timeout. Read its output and re-arm
  it after each exit while lanes are open. The only saved state is the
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
