# Fleet

Machines every coordinator uses. One coordinator (named below) writes this file; every other
coordinator reads it in place, or gets a copy it never edits. Keep it out of public repos.
Each overlay's COORDINATION.md names this file's path as `Fleet file: <path>`.
Writer: <coordinator>. Last reviewed: <YYYY-MM-DD>.

## Machines

| Name | Role (what lanes go there for) | Worker | How to reach it | Active hours | Notes |
|---|---|---|---|---|---|
| <name> | <coordinator only / default worker / containers and VMs / Windows / macOS> | <`lane`, or blank for none> | <`lane --host <name>`, SSH alias> | <always / hh–hh zone> | <limits, disposable or not> |

A lane goes where its resources are. A `default worker` row matches any lane no other row
matches; with no such row, the lane runs locally, as the skill says.

## Harness

- Lanes run as: <harness> (until <YYYY-MM-DD>, then <harness>). `coordinator.py audit` flags
  the date once it has passed.
- Pinned skill: `<path to the installed lane-coordinator skill directory>`
  Use an absolute or `~/` path to the directory containing `SKILL.md`, not to a script.

## Disk

Disk floor: <N> GiB free on <machine or filesystem>. The writer of this file leads
cleanup requests for shared machines; each project cleans up only its own folders.

## Retired

Names and tools that must not appear as current facts in overlays or scripts. Put each
name, tool or command in one backticked span. Overlay lines that mark a reference as
retired or historical are skipped.

- `<old-machine>`
- `<old-path>`
- `<old-wrapper.sh>`
- `<lane command --removed-flag>`
