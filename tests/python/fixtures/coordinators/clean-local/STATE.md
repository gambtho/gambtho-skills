# example state

Last updated: 2026-11-28. Last lane number used: **W12**.

**Goal (required):** People can install the tool in one step (2026-11-20).

## Outcomes (required, 3–7 rows)

| ID | Who can do what, where | Status | Evidence | Last tried |
|---|---|---|---|---|
| O1 | A new user can install it on Linux | untried | — | — |

## Critical path (required)

1. W12 — O1 — W12 — active

## Plans in flight (required)

| Plan | Source | Outcome | Done | In progress | Next unstarted |
|---|---|---|---|---|---|

## Open lanes

| Lane | What / report | State | Next actor and action | Launch |
|---|---|---|---|---|
| W12 | Fix the installer; worker-a (default); reports/W12-REPORT.md | Active | W12: finish | lanes/12-launch.json |
| W11 | Docs; merged and tried | Closed | none | lanes/11-launch.json |

## Needs the human

1. none

## Decisions in force

- D1 (2026-11-20): Rebase only. Full record: DECISIONS.md.
- D2 (2026-11-27): herdr-lane is the current lane tool.

Launch template: `lane --host worker-a start example --prompt lanes/W12-fix.md --creation-id <uuid> --label W<n> --by <project>-coord --json`.
