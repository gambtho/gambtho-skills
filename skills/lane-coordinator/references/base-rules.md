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
  Archive untracked and ignored files too; `git diff` does not capture them.
- A finished lane active after its report may still be answering the human in its pane.
  Ask before any cleanup that would close it; the wake is not noise.
- A step only the human can run (from a plain shell, not an agent pane) goes to them as a
  short script that keeps going after a failure and prints a summary, not a long pasted line.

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

## Retire inactive projects, not just old rows

- Weekly, on explicit close, or when the disk or STATE budget is breached, run
  `coordinator.py retirement-audit --root <folder>` privately. It ranks report groups over
  50 MB by logical bytes. Groups are top-level subfolders, files sharing a numeric task
  prefix, or single files. `Unknown entries` lists links and unreadable or special entries;
  affected report groups stay out of the checklist. `Old small groups` lists up to 20 groups
  of 50 MB or less whose newest file is at least 90 days old. That view is advisory only.
- The project view lists each declared repository once, with active/inactive status,
  last activity, evidence pointer, and count of distinct lane IDs. Declare `owner/repo`
  in the COORDINATION `## Repositories` table: its first cell accepts a comma-separated
  list and optional `owner/repo (Alias)` labels. STATE plan and retired-topic rows can
  also name a repository or refer to its alias. No repository table means the project
  view is `not checked`.
- Numbered records link to declared repositories through `prs:` references like
  `owner/repo#123`, explicit metadata, or `<project>-<number>` task IDs. STATE and
  ledger references to a declared repo or its unambiguous alias also count. Prompts
  and reports without project fields inherit from the matching lane number. The audit
  never creates a project from a title, filename, or undeclared PR. Unmatched evidence
  appears in one `unattributed` summary and never becomes a nomination. Old lanes of
  active projects aren't nominations; closed STATE rows have their own archive section.
- An attributed STATE or ledger row change, or added or edited prompt, record, or numbered
  report, resets inactivity for the whole project. File deletions and unchanged renames or
  archive moves do not count as work; a deleted lane retains its last work date. The audit
  uses this folder's first-parent Git history or an explicit activity date (`Last activity:`,
  `Last updated:`, or `Date:` followed by `YYYY-MM-DD`), not mtime or due dates. The default is strictly more than 21
  days (`--inactive-days` changes it). If history is incomplete or over budget, automatic
  projects are `not checked`. Verify ambiguous attribution or undated local changes before
  nominating anything. Use `--topic <alias-or-owner/repo> <YYYY-MM-DD> <source-pointer>` to
  supply or override dated evidence for a declared repository; it does not declare a
  project or override a pin or a live reference.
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
- A question from the human is not a ruling. Their answer to an in-grant lane question decides only that step.
  An answer the owner types into the lane's pane counts without a ledger entry.
- Ask one deciding question at a time. Follow-ups wait for the answer.
- If several lanes are blocked by the same verified cause, send the owner one message: affected lanes,
  evidence, what can continue and the single decision if needed. Group only observed matches;
  never merge distinct approvals.
- A lane's draft addressed to people is rewritten in the human's voice before approval: short, plain, never verbatim.
  Posts under the human's account say "I". Check write permission before drafting, posting or resolving threads in another repo.
- Verify setup commands, UI steps and limits in code, docs or a run on the target. Otherwise say it's a guess.
- Give the owner one numbered action per step when order matters.
  Keep single answers, option sets, card choices and evidence as-is.

## Writing prompts and starting lanes

- Prompts use [lane-template.md](lane-template.md): `# Goal / # Scope / # Done when / # Report location`.
- Each limit in a prompt says what it protects; resource names match the target host's
  naming rules. Stop rules name the failures that count, never "anything".
- Launch through the installed bundled coordinator's start, recovery and input contract.
  Add only the project overlay, [lane-rules.md](lane-rules.md), any effort file and any
  selected review profile that the task needs. Save the bundle's receipt and use its exact
  lookup path for uncertainty; never invent a second launch recipe here.
- Whenever a lane is open or the opted-in ledger has PR rows, keep
  `scripts/coordinator.py watch --by <coordinator-id>` running as a **background** command
  (Claude Code: `run_in_background`). On a harness without a
  background-command tool, run it in a separate persistent terminal, not as an untracked
  shell job. Restart it after it exits, after each lane start, and after a session restart or
  compaction. Its cursor is per name under
  `$XDG_CACHE_HOME/gambtho-skills/coordinator-watch/` (or `~/.cache` when `XDG_CACHE_HOME`
  is unset), and it saves no other state. In ledger mode add `--open-items-root <folder>`
  to this same watch. Its cursor is not an obligation list or a substitute for the full
  reload and fresh pending-attention read.
- Check for a held instruction before sending another: `instruct` silently replaces it. Combine
  them, check delivery and withdraw stale held instructions before cleanup. Rules a lane needs
  belong in its prompt or `lane-rules.md`; an instruction may never reach a busy lane.
- Reading a lane you cannot see starts with the bundled skill's status, report and instruction
  mechanics. Re-check live activity before calling it stuck or waiting on the human. For a
  held instruction or failed delivery, use the bundle's lookup and recovery path; ask the
  human for a pane check only, never to paste a prompt.
- An issue-based lane: before writing its prompt, check merged PRs for `#<n>` and read the
  default branch; its PR says `Closes #<n>` or `Part of #<n>`.
- Read each repository's instruction files one at a time, after listing them.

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
- Keep a security-concerns register (`reports/SECURITY-CONCERNS.md`) from lanes' Security
  concerns lines; review it weekly.
- Reader-facing documents go through `/cold-read` before any PR.
- Publish task branches and PRs only with `lane publish`. No manual `git push` or `gh pr create`.
- For public and private repos alike, keep a non-empty `private_words` list in the project's
  controller config. Agree on it with the human at enrollment. Never put the words in the repo.
- Prefer specific words over short ones. Matching is by case-insensitive substring in what the
  push adds: branch, PR title and body, added diff lines, commit messages, identities and paths.
- A repo with different owners gets its own authority columns in the overlay, including how
  pushes to others' branches are done.

## Pace and risk

- At most about three areas moving at once.
- The first real run of a new path that changes a worker's services goes on a disposable
  machine, after checking that its undo covers every step. A restriction ships with a check
  that the coordinator's routine commands still work.
- Changing the human's config on another machine: back up first, write the new text to a
  file and append it, and check the result parses before moving on.
- For an unfamiliar command or subcommand, read `--help` or `<tool> help <cmd>` first;
  never run it bare or with dummy input to discover usage.

## Friction loop

- When the human corrects you on process, add one line to `reports/SKILL-FRICTION.md`:
  `- YYYY-MM-DD: what happened · what the human wanted · generic? (y/n)`.
- Weekly, `coordinator.py weekly` lists the lines and their ages. Generic lines go into one
  skill PR a week (with tests where a script changes), gathered by the coordinator the
  overlay names; the human merges it. Retire a line by citing the merged commit. Project-only
  lessons stay in the overlay. A line older than 14 days and not retired is an audit row.
