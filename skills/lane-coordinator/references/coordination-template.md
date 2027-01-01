# <project> coordination

Stable facts for the coordinator. Volatile state lives in `STATE.md` in the same folder.
Lane prompt drafts: `lanes/<prefix><n>-<slug>.md`; follow [draft cleanup](base-rules.md#drafts-and-copies).
Read reports with `lane report <task>`; use private session scratch for PR bodies and issue drafts.
People: `PEOPLE.md` (or an existing people section here). Project-wide lane rules live in `AGENTS.md`; refer to them rather than copying.
Shared process: the skill's `references/base-rules.md` and `references/lane-rules.md` (pointers, not copies).
Fleet file: <path to the fleet file; machines live there, not here>.
Coordinator profile: ~/.developerlanes/attention/<name>.json
Lane prefix: <one uppercase letter, default W, or lowercase letters followed by -w>. STATE budget: <words, if lower than 1,600>.
If `coordination.json` sets `lane_prefix`, it takes precedence over this line.
Last reviewed: <date>.

## Repositories

| Repo | Coordinator checkout | Merge owner / policy | Conflict method | WIP limit | Review profile |
|---|---|---|---|---|---|
| <owner/repo> | <path> | <who merges; strategy; required checks/reviews; contribution rules> | <merge the base in, or rebase; repo rule source> | <max open PRs; source> | <verified profile/alias path, or none> |

Keep executable plan/task IDs and current review evidence in lane prompts/reports,
not the stable repo table. Verify repository identity before assigning a profile.
Set **Review profile** to `none` to skip the weekly private review-store check for that repo, even if it is listed in `coordination.json`. Leave the cell blank to use the default store.
Simplification reviewer: <strongest available model that didn't write the design>.

## Hosts

After migration this table holds only project-specific host facts (a host this project may
not use, a project path); machines and roles come from the fleet file. To avoid local winning
by omission, match each lane to `Use for`; local is the fallback when no row matches. Every
worker is `lane`: record its saved enrollment and fleet allowlist instead of a separate
binding or command contract. This table grants no setup or launch authority; STATE keeps its
single coordinator writer. Host checks record tools/access only, not lane or PR readiness.

| Host alias / SSH user / OS hostname | Worker | Use for | Project root | Checkout / Worktree root | Binding or reason | Startup / fetch | Host check (time / tools / access) |
|---|---|---|---|---|---|---|---|
| <host bindings> | `lane` | <matching lane work> | <absolute host path> | <host-local paths> | <saved enrollment and allowlist> | <lane command and report task ID> | <time; tools/access ready or unknown and why> |

## Authority table

Record confirmed authority, including the actor and source. Unfilled rows grant
nothing. PR-body authority is a project decision, not a blanket requirement that
lanes draft every public post.

| Action | Who may | Otherwise | Source |
|---|---|---|---|
| Open PRs / write PR bodies | <actor, repos, direct or draft, constraints> | <approval path> | <human's decision and date> |
| Reply to a person's review / other public posts | <actor, destinations and exact limits> | <draft exact text for the human> | <decision and date> |
| Handle bot review threads | <actor and limits> | <approval path> | <decision and date> |
| Write STATE / close a lane row | <single coordinator writer> | <other sessions' notes location> | <decision and date> |
| Git publication / merge | <actors and limits; reference AGENTS.md> | <human decision> | <decision and date> |
| Human away | <already-authorized work and maintenance> | <what waits for the human> | <decision and date> |

## Routines

Project-owned commands; replace placeholders with confirmed commands and limits.
An unfilled command uses the skill's manual fallback; entries do not expand authority.

| Routine | Command (including working directory) | Budget | Output |
|---|---|---|---|
| Morning | `python3 <skill>/scripts/coordinator.py morning --root <this folder> --project <lane project> --fleet <fleet file>` | <time/query limit> | <brief, sweep, disk, notes, asks; unknowns> |
| End of day | `… coordinator.py eod --root <this folder> …` (writes STATE-DRIFT receipts) | <limit> | <drift receipt; unpushed commits against local upstream or no upstream; unknowns> |
| Weekly | `… coordinator.py weekly --root <this folder> … --json-out reports/AUDIT-<date>.json --previous <last week's JSON>` | <limit> | <audit table, friction, lane-review PR> |
| Drift check | <project drift-check command, if other than the shared checker> | <time/query limit> | <local drift report path; observation time and unknowns> |
| Morning sweep | <project sweep command, if other than the shared checker> | <time/query limit> | <current PR/lane observations and unknowns> |
| Disk check (end of day + weekly) | <filesystem free-space command; five largest lane folders with sizes; explicit roots> | <time limit; minimum free GiB, e.g. 100> | <private report path; observation time; below minimum: Needs the human; failures: unknown> |

For the shared checker command/config, see [morning.md](morning.md); adopting it is project-owned.

For `coordinator.py` morning, eod, weekly and audit: 0 means reads worked and nothing in
the routine's attention list applies, 1 means needs attention, and 2 means unknown or
invalid usage. Read the output even when findings and
unknowns occur together. Record failed checks or exhausted budgets as unknown, not clean.

## Recorded environment limits

What does not work where, so "check before telling" can read it: one line each, with the
host or OS, what fails, how it was observed and the date.

- <host/OS>: <what does not work or needs a workaround> (<observed how>, <date>).

## Project facts

Private-word list (`private_words`): <controller project config location>; changes approved by <human approver>.
Record the location and approver only, never the words themselves.

<Only stable facts not already owned by AGENTS.md or repo instructions. Name the
source for confirmed rules; don't promote a lane's own plan into human intent.>

## Writing

<Voice preferences and flagged phrases the user has corrected. Per-person tone goes
in PEOPLE.md, falling back to an existing people section here.>
