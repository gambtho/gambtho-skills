# Reload and pilot the open-items ledger

Legacy mode is the default: use STATE for waits. To opt in for one coordinator, record
`Open items: ledger` in that coordinator's private `COORDINATION.md`. This is a project
setting for the coordinator to read, not a flag that the scripts discover. A missing
ledger after opt-in means coverage is broken, not that there are no waits. A file on its
own is not a cutover: routines also show it during a side-by-side trial.

Commands below use `root` for the absolute private coordinator folder, `coord` for the
assigned coordinator name, and `checker` for the absolute path to the installed skill's `scripts/coordinator.py`.

## Reload before acting

On the first turn, after restart or compaction, and whenever you're unsure a reload
finished, rebuild the active set before the next coordination action. Use a
post-compaction callback only if the harness supports it. Otherwise do this on the first
summarized turn, even if the summary says nothing changed.

1. Read project identity, the applicable rules and authority (including `AGENTS.md` and
   `COORDINATION.md`), and `STATE.md`. Refresh live lane state using the bundled skill.
   Goals, outcomes (including pending tries), plans and decisions in force stay in STATE.
2. In ledger mode, reread the **whole** `OPEN-ITEMS.json` and run
   `python3 "$checker" open-items --root "$root"`. Use this full view, not the last watch
   delta. Account for every ID in the printed count, including parked and unknown rows.
   A resolved candidate still needs reconciliation. If output is long, capture it privately
   and read it in pages, noting how many IDs you read and how many remain. Truncated or
   unread output is incomplete coverage. If the checker says the ledger changed, discard
   the view and rerun. Missing or malformed JSON gives no usable view; repair or recover
   the current ledger, then reread it. A failed live read keeps the affected row unknown;
   don't close it or act as if its evidence were verified. Exit 1 can mean either a ledger
   error or a view with unknown rows; read the diagnostic and the rows, not just the exit code.
   An empty ledger exits 0 but says it is empty and when the file was last written (UTC).
   This is not evidence that every wait was recorded. Check live attention as usual.
3. Read pending attention from scratch, without `--cursor`:
   `lane wait --attention --by "$coord" --timeout 0 --json`. If the controller can't be
   read, mark attention coverage unknown. Inspect exact cards, reports and uncertain start
   IDs through the bundled skill's lookup paths. Pickup doesn't resolve an obligation;
   neither does a missing card. A replacement card hash is a different decision target.
   Read `STATE-archive.md` or legacy history only for a lookup or closure reconciliation.
4. Recheck exact evidence before acting. Don't restore approvals from a summary or from
   the ledger. An open PR can show CI failing, CI running, open review threads or
   other blockers. More than one can appear. A PR with a matching head, passing CI,
   complete thread coverage and no visible blocker is ready for the owner to look at,
   even in a repo without a merge queue. Missing CI (including no rollup), incomplete
   threads or other missing evidence stay unknown. Queued and merged describe lifecycle,
   not readiness. A changed head needs reverification before acting on the row. For a
   PR ask, use the full `asks.py` check and current head, CI and gate evidence.

In ledger mode, use `--open-items` on morning, end-of-day and weekly commands so they
require the file. Add `--open-items-root "$root"` to the existing `watch --by "$coord"`
command, rather than starting another listener. This checks PR rows every 15 minutes
while the stream runs and sources can be read. Restart the existing watch as usual after
reboot. Don't claim the interval while offline or without a running watch.

### One-shot watch

If the harness wakes when a background command exits rather than on output, use
`watch --by "$coord" --open-items-root "$root" --exit-on-change` instead. It still
polls every 15 minutes, even if there are no PR rows. An unavailable PR read isn't
itself a confirmed change.

- Exit `0`: an actionable lane change (cursor saved), a saved row edit, or a confirmed
  PR observation changed. Run the full `open-items` view and re-arm one watcher.
- Nonzero with `watch stopped after …`: the watch reached its time limit, not a
  change. Re-arm if you still need coverage.
- Other nonzero exits: check the diagnostic, for example a failed ledger scan, lane
  wait, or cursor write. Fix the problem before re-arming; don't loop on failure.

Startup prints a fresh ledger baseline without waking on it. Ledger changes between
watchers aren't replayed; the new baseline shows current state. The lane cursor is
separate and reused if still valid. If the harness can't wake on either output or exit,
use a supported lane wake and run `open-items` yourself; ledger-only changes won't wake it.

## Pilot before switching

1. Make a private trial folder with a copy of STATE. Leave the live folder in legacy
   mode. Inventory `Needs the human`, other waits in STATE, open lanes and a fresh read
   of pending attention. Check each against its live evidence. Seed the outstanding
   obligations in the **trial** folder's `OPEN-ITEMS.json`, not the transcript or closed
   history. Don't invent a PR head, card hash or prerequisite. If a wait can't be
   represented or reconciled, leave STATE in charge and defer the switch.
2. Use version 2 (`{"version": 2, "items": []}`) and the [row formats](#ledger-format)
   below. Existing version 1 files still work.

   Validate the whole candidate with `python3 "$checker" open-items --root "$trial"`
   (`trial` is the private trial folder). Compare both views against the fresh evidence:
   account for each outstanding wait in the ledger, and explain every extra or changed
   row. Resolve gaps before switching. Keep uncertainty visible, not cleared.
3. Rehearse reload on the copy. Check that a missing file and malformed JSON both
   report failure, not zero. Restore the valid file and repeat the first-turn checklist
   after discarding the old view, with an outstanding card. Confirm the exact current
   card is found, a replaced card isn't treated as answered, and a queued PR and any
   unavailable sources remain visible. Rehearse rollback below on the trial files.
4. Re-read the live sources and STATE before cutover; the trial can be stale. Refresh the
   trial STATE and candidate and rerun the full comparison. Install the validated ledger
   by same-directory atomic rename, rechecking the revision you read before replacing
   any existing ledger. Record `Open items: ledger`
   and update the watch and routine invocations. Then replace migrated waits in STATE
   with ledger IDs or a link to the full view. Include waits in `Waiting on others` and
   pending actions in the Outcomes table, but keep the Outcomes facts. Keep all five
   cells and launch identity of every required `state-row@1`. Don't keep two editable lists. If interrupted,
   reread the setting, ledger and STATE and finish reconciling before acting.

Only the coordinator writes the ledger. Record an obligation before handing it off.
For each later edit, validate the whole candidate in a private staging folder with the
current STATE. Before replacing the live file, check that its bytes still match what
was read at the start of the edit. If they differ, reread and reconcile. Otherwise
replace by same-directory atomic rename. Store no live status, approvals or answers.
Remove a row only after positive resolution or explicit cancellation; keep material
decisions in their usual home. Use the bundled closure procedure for completed task rows.

## Ledger format

Each row needs a stable slug `id`, `kind`, `subject`, `actor` and `action`. `topic`
(a slug) and `not_before` (UTC `YYYY-MM-DDTHH:MM:SSZ`) are optional. Parking a
row does not hide it. Numbers are positive integers. A task reference has `project`,
`number` and optional `host`.

- `pr` subject: `repo` (`owner/repo`), `number`, `head` (full lowercase commit SHA).
  Optionally add `after_merge: {"task": ..., "actor": ..., "action": ...}` for a
  close-after-merge step. The view marks it due when the recorded head is merged.
  Confirm the follow-up separately before removing the row. The main `action` is
  what was recorded, not a live verdict; use the live status to spot new blockers.
- `gate` subject: `task` and `card_hash` (exact SHA-256). Use this when there is
  a real lane card, not as a placeholder for a no-card decision.
- `owner` subject: stable slug `key`, `wait` (`decision`, `try`, `command`, or `reply`),
  and `evidence`. State what would settle it and where to verify that (e.g. `Owner
  approves a design in the review record`). Set the owner and requested step in
  `actor` and `action`. The checker shows the criterion; it does not run the command,
  inspect the referenced source or treat its existence as a reply or approval.
- `dependency` subject: `waiting` names what is blocked, and `requires` is a nonempty
  array. **All** prerequisites must be met. `waiting` is a tagged reference:
  `{ "kind": "step", "id": "upgrade-window" }`, `task` with `task`, `pr` with
  `repo` and `number`, `gate` with `task` and `card_hash`, or `owner` with `key`. These
  references label the waiting target; they don't look up other rows by ID.

Each prerequisite is a tagged object:

| `kind` | Other fields | What settles it |
|---|---|---|
| `merged_pr` | `repo`, `number` | The PR merged. |
| `delivered_gate` | `task`, `card_hash` | Verified delivery of the answer for that exact card. |
| `accepted_outcome` | `id` | The named STATE outcome records `works` with evidence and a try date. |
| `accepted_task_outcome` | `task` | Legacy predicate; task completion by itself does not settle it. Use a named outcome when available. |
| `verified_evidence` | `evidence` | The coordinator manually checks the stated criterion, e.g. a try result or another coordinator's reply. |

For example, a rollout pause can wait for two merges and a recorded try:

```json
{
  "id": "rollout-window",
  "kind": "dependency",
  "subject": {
    "waiting": { "kind": "step", "id": "rollout-window" },
    "requires": [
      { "kind": "merged_pr", "repo": "example/service", "number": 42 },
      { "kind": "merged_pr", "repo": "example/client", "number": 8 },
      { "kind": "accepted_outcome", "id": "O1" }
    ]
  },
  "actor": "coordinator",
  "action": "Schedule the rollout window"
}
```

The view lists every prerequisite. It can report a resolved candidate only when it
can verify them all. Manual evidence stays open in the view; reconcile it against
its source and confirm all other prerequisites before doing the dependent action.

### Moving from version 1 to 2

No change is required to keep using a version 1 file. To use the new fields, update
all installs that read the same ledger before switching it to version 2. In a staged
copy, change `version` to `2`. For each existing dependency, wrap its `requires`
object in an array and replace its `waiting` task with
`{ "kind": "task", "task": <the original task object> }`. Existing PR and gate
rows don't need changes. Validate the staged copy and replace the live file using
the same checked write as above. An older checker cannot read version 2. Before
downgrading to one, roll back to STATE as below; don't restore a stale copy of the ledger.

## Roll back without losing waits

1. Stop making handoffs and reload the current ledger, live evidence and pending
   attention. Reconcile any candidate before leaving it out. If the ledger is unreadable,
   recover it and reconcile first; don't switch to an empty list.
2. While still opted in, export every outstanding row into the **current** STATE, not
   the pre-pilot copy. Put back human waits, open lane next actions and other waits in
   their normal sections. Include parked and unknown rows, with actor, action, exact
   subject/evidence pointer and any resume condition. Preserve the five-cell lane rows,
   launch identities and STATE changes made during the pilot. Reconcile pending attention
   that arrived since the pilot began. Save STATE using the template's checked write.
3. Reread STATE and compare it with the whole ledger. If either changed, reconcile again.
   Only after every outstanding obligation has a home in STATE, stop the ledger watch,
   move `OPEN-ITEMS.json` to a private backup under a different name (don't delete it),
   remove `Open items: ledger`, drop `--open-items` and resume the watch without
   `--open-items-root`. Reread STATE and pending attention in legacy mode. If interrupted
   before the switch finishes, reconcile the saved ledger and STATE before acting.
