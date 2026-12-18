# <project> state

Volatile. Re-check GitHub before trusting any PR state here. Stable facts: `COORDINATION.md`
and `AGENTS.md`; people: `PEOPLE.md`.
Last updated: <date>. Last lane number used: **W<n>**.
Last end of day: <date time>.
Last weekly pass: <date>.
Single writer: <coordinator session; other sessions leave notes at the project report path>.

<!-- Writing it: re-read before replacing and refuse to overwrite a file changed since you
read it; take every time from `coordinator.py now` in the same step; write a same-directory temp file, check it is nonempty with unique lane rows,
recheck the original, then rename. Re-read after a `lane` command updates a row. One
commit per coherent update where the project versions STATE, staging named files only
(never `git add -A` or `commit -a`). After a rule or ownership
change, reconcile affected prompts and STATE in the same update and mark old instructions
superseded. Replace, don't add: one home per fact. Keep only open task rows. Use the
bundled coordinator's task closure, `STATE-archive.md` and cleanup procedure; existing
`CLOSED-*.md` files are read-only legacy history and are never new destinations. Task
closure does not accept an outcome: record untried outcomes separately with their owner and
next try. Keep STATE within its word budget (1,600 words unless the overlay sets less; the
drift check counts it): open lanes, outcomes, plans in flight, decisions in force, needs
and next steps. Never trim Plans in flight. A decision still in force never moves to the archive.
Propose an exact deletion list with sizes for bulky outputs and require approval of that list
before deletion. Unknown safety or
size is not deletion-ready. The bundled skill owns cleanup order; applying a cleanup plan can
remove a worktree, so the project's deletion authority still applies. Pick-up test: a fresh
session can state the goal, each outcome's status and the human's next
decision from this file (and the full live view in ledger mode). With `Open items: ledger`
in COORDINATION.md, replace migrated waits with pointers; preserve the lane row and launch
identity. See open-items.md for reload, cutover and rollback. -->

**Goal (required):** <one line in the human's words> (<date>).

## Outcomes (required, 3–7 rows)

The coordinator proposes rows and status changes; the human confirms. A merge never sets
`works`; only a try does. Stale: a merge touched the area after the last try, or the last
try is over 7 days old.

| ID | Who can do what, where | Status | Evidence (how tried, by whom; observed or the human's word) | Last tried |
|---|---|---|---|---|
| O1 | <who> can <do what> on <which setup> | works / partly / doesn't / untried | <evidence> | <date time> |

## Critical path (required)

Links only, each with the outcome it moves, an owner and a one-word state. Mark rehearsal
and dogfood steps `rehearsal`. Recheck when a lane reports or something merges, respecting
each decision's scope; do not make route-specific dependencies global.

1. <step link> — O<n> — <owner lane or person> — <state>
2. <step link> — O<n> — **unowned** — <state> ← raise this first
3. <step link> — O<n> — rehearsal — <owner> — <state>

## Plans in flight (required)

Keep this table even when empty; never trim or archive it at end of day. Keep one row
per approved multi-PR plan until its last piece merges or the human drops the plan.
Cite the IDs of the Outcomes rows it moves. A plan without an outcome is off-goal:
stop and ask the human. When the last piece merges, try each linked outcome next or
record the pending try, owner and date against it before removing the plan row.
In ledger mode, keep the outcome and date here and link to the owner-try item for the action.
Link to the approved plan and keep its pieces named and ordered at the source, including
issues folded into the plan. Name the first piece not yet started, or use `none unstarted`
if all remaining pieces are in progress.

| Plan | Source | Outcome | Done | In progress | Next unstarted |
|---|---|---|---|---|---|
| <plan name> | <approved plan link> | <outcome IDs, e.g., O1, O2> | <merged piece names or PR links> | <active piece names or PR links> | <piece name and link, or none unstarted> |

## Open lanes

Status, PR numbers without heads or CI, next actor and action, and report path. Keep only
open tasks here; after the bundled closure procedure, move untried outcome obligations to the
Outcomes table rather than keeping a closed task open. A parked lane's row holds all current
resume conditions and who decides (a person, or none if automatic).

| Lane | What / report | State | Next actor and action | Launch |
|---|---|---|---|---|
| W<n> | <outcome; host, worker, reason; PR numbers; report path> | Active / Waiting / Paused / Ready / Awaiting try | <actor: next action> | <receipt path and task ID, or Manual> |

Closed recently: <W<n>, …>
Parked: <links to paused lane rows, without repeating their facts>.

## Needs the human

Legacy: priority-ordered one-liners; link to a lane row rather than repeating its facts.
In ledger mode, point to `OPEN-ITEMS.json` or its item IDs instead of copying waits.
Use owner rows for no-card decisions, tries, commands and replies. Put a published
lane's close-after-merge action on its PR row. Point the lane's next-action cell to
the ledger ID; keep all five cells and the launch identity.

1. <decision or action and link, or none>

## Waiting on others

Legacy: only waits not already a lane row's next actor. In ledger mode, point to
ledger IDs instead of repeating prerequisites, people or actions.

- **<person>:** <question or action and link>

## Decisions in force

Keep at most about 10, only those not already in the project's rule files; name each
decision's scope in about 25 words with a pointer to its full record. Done or superseded
ones move to the archive; past 10, ask the human which to retire or fold into a rule file.

- D1 (<date>): Keep deployment manual until rollback checks pass; the release owner confirms readiness before each rollout. Full record: `reports/decision.md`.

## Session notes

In-flight judgment that isn't a decision yet, and logged rehearsal overrides with dates.

## Upcoming

Only dated or triggered items not already in a lane row.

- <date or trigger>: <what>
