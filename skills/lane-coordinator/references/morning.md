# Shared morning sweep and STATE drift

## Routines through `coordinator.py`

Coordinators run the routines through one wrapper, which adds `lane brief`, the fleet
file's disk floor and a live re-check of STATE's asks around this checker. Keep these
commands in the skill; list only project-specific extras in COORDINATION.md.

```sh
python3 /path/to/lane-coordinator/scripts/coordinator.py morning --root ~/example-local --project example --fleet /path/to/FLEET.md
python3 /path/to/lane-coordinator/scripts/coordinator.py eod --root ~/example-local --project example --fleet /path/to/FLEET.md
python3 /path/to/lane-coordinator/scripts/coordinator.py weekly --root ~/example-local --project example --fleet /path/to/FLEET.md \
  --json-out ~/example-local/reports/AUDIT-<date>.json --previous ~/example-local/reports/AUDIT-<last week>.json
python3 /path/to/lane-coordinator/scripts/coordinator.py audit --root ~/a-local --root ~/b-local --fleet /path/to/FLEET.md
python3 /path/to/lane-coordinator/scripts/coordinator.py now
python3 /path/to/lane-coordinator/scripts/asks.py example/project#12
```

What each writes: the wrapper writes nothing but an explicit `--json-out`. `morning` runs
this checker's sweep, which advances `.morning-last-run`; `eod` and `weekly` run
`--check --no-save`, which writes the STATE-DRIFT receipts and never the sweep stamp. A
folder without `coordination.json` shows the checker as not checked. A failed `lane brief`
or checker run is unknown and makes the exit code 1.

`eod` also reports how many coordinator-folder commits are ahead of the current branch's
local upstream ref, or `no upstream`. It does not fetch, commit or push. A missing local
upstream ref or failed Git read is unknown and makes the exit code 1.

`audit` is the weekly drift check. Each row names `file:line`, the check and the owning
coordinator (folder name with `-local` → `-coord`): `pointer` and `copy` (the overlay points
at `base-rules.md` and `lane-rules.md` and holds no copied base sentence), `stale-fact`
(a name or tool from the fleet file's `## Retired` list or `--stale`),
`state-shape` and `state-budget` (template sections;
words against 1,600 or the overlay's lower `STATE budget:`), `prompt-shape` (lane prompts
inside a Git repository use the last change on the current branch's first-parent history;
a prompt with no commit is treated as current, while prompts outside a repository use mtime.
Prompts in the last 7 days have `# Goal`, `# Scope`, `# Done when`, `# Report location` in
order; `--prompt-days` widens this window), `launch-line`
(new starts require `--creation-id`, `--label <prefix><n>`, `--by <project>-coord`;
angle-bracket placeholders are templates; `--lookup` and `--withdraw` are follow-ups),
`friction-age` (open line older than 14 days), `friction-format`, `temp-rule` (an `until
<date>` that has passed, also in the fleet file) and `lane-review` (with
`--lane-review-repo`: a "lane review" PR open more than 7 days). `--previous` marks rows
that were also in last week's JSON; those go to the human.

The audit doesn't walk archived prompt subdirectories or ordinary reports. It reads
Markdown prompts directly under `lanes/` once for both shape and legacy archive-write
checks, and skips binary prompts. Top-level STATE archives are checked only for readability.
The audit scan
uses one 30-second budget across all roots (`--time-budget SECONDS` to override). If it
runs out, the audit prints the rows it has and an incomplete-coverage note, including in
JSON. Exit 1 means findings or an exhausted budget; 0 means a completed scan with no rows.
In `weekly` this budget applies to the audit section, not the other checks.

The audit reads `.sh`, `.py` and executable text under `scripts/` without following
script symlinks. It checks retired script names and references, and checks literal `lane`
commands in scripts and overlay examples against local `lane <subcommand> --help`.
Unknown commands or long flags are `stale-command` rows. It understands shell continuations
and literal Python argument lists, but does not expand variables or execute scanned code.
If `lane` is absent or help can't be read, the audit notes the skipped coverage.

A local script that shares a name with a bundled coordinator script but differs in content
is a `forked-script` (checked under `scripts/` and at the overlay root). With a `Pinned skill:`
path in the fleet file, a different explicit path to `lane-coordinator` in an overlay doc
or script is a `skill-path` row. `weekly` groups these findings, stale commands and retired
references by file at the end, under **Delete or archive?**. Ask the human to review the
list in one reply; remove stale lines rather than whole files that are still in use.
The routine deletes and archives nothing.

`asks.py` prints, for each PR, its state, `mergeable`, merge state, merge queue, head, review
states and full bodies, plus any unresolved review-thread comments since the last push (the
later of the head commit's date and its last force-push). Only an open, `MERGEABLE`, unqueued,
non-draft PR with no change request since that push says `ASK`. A bare `#N` resolves only
with `--repo` (or, from `coordinator.py`, a `coordination.json` with exactly one repo);
otherwise it is unknown. Exit 0 means every PR is `ASK`.

## The checker (`morning.py`)

Run the bundled checker from a configured project, or select its root explicitly:

```sh
python3 /path/to/lane-coordinator/scripts/morning.py --root ~/example-local
python3 /path/to/lane-coordinator/scripts/morning.py --root ~/example-local --check
```

Requires Python 3.10+, `gh`, and a POSIX host. Git is used for the advisory local
STATE commit. The checker reads GitHub; it never mutates PRs/issues/notifications,
edits STATE, reserves lane numbers, deletes files, or runs cleanup.

## Project configuration

The selected root must contain `coordination.json`; there is no fallback project,
repository inventory, or personal login. Existing configured projects keep their
base settings, with the optional imported-prefix extension below. A minimal base file is:

```json
{"repos":["example/project"],"me":"example-user"}
```

Existing keys remain accepted: `repos`, `ours`, `own_only`, `watch`, `aliases`,
`notifications`, `internal_tracker`, `me`, `record_files`, `shared_root`,
`decision_prefix`, `lane_prefix`, `legacy_lane_prefixes`, and `tracked_series`. Unknown keys are errors.
`legacy_lane_prefixes` is a list of `W` or lowercase letters followed by `-w`, for example
`["old-w"]`. Imported prefixes affect observation only, never allocation; the active
`lane_prefix` remains unchanged. Omitted or empty lists retain legacy `W` observation;
repeated prefixes are deduplicated.
Groups are subsets of repos; watch entries are `["owner/repo", 12]`; aliases map
shorthand to repositories. Relative paths resolve against the selected root;
`~` expands, shell expressions do not. Local text inputs are capped at 1 MiB.

Login precedence is `--me`, base `me`, then authenticated `gh api user`. Unknown
identity leaves dependent activity unknown; no guessed author/global search.
Summary labels use the first configured alias for a repo, else its basename.
Notifications and the internal tracker default **off** in a configured project.
When externalizing former defaults, explicitly retain intended flags and aliases.

Other supplemental settings belong in optional `coordination-checks.json`, not in
`coordination.json`; other consumers must support its imported-prefix extension before use:

```json
{"limits":{"seconds":300,"queries":10}}
```

`limits` can lower the default 300 seconds / 600 HTTP requests. Every read/page,
identity lookup, watched issue and review-thread query consumes the same budget.
Five seconds are reserved for output publication. Network reads are individually
bounded to 30 seconds; captured stdout/stderr is bounded to 16 MiB per command.
Pagination follows `Link rel=next`, including short nonfinal notifications pages.
Failure, malformed data, truncation or exhaustion means unknown, never clean.
The limits are not throughput guarantees; busy windows may need explicit `--since`
recovery. There are no automatic retries or timeout increases.

For `internal_tracker: true`, supply its target in the sidecar:

```json
{"internal_tracker_source":{"host":"git.example.test","repo":"example/tracker"}}
```

## Optional local observations

Add only the resources the coordinator wants observed:

```json
{
  "checkouts": [{"repo":"example/project","path":"~/project"}],
  "disk": {
    "filesystem":"~", "minimum_free_gib":50,
    "projects":[{"name":"example","path":"~/example-local","budget_gib":100,"timeout_seconds":60}],
    "output_roots":["lanes","reports","~/project-worktrees"],
    "caches":{"go":"~/.cache/go-build","uv":"~/.cache/uv","npm":"~/.npm"},
    "cache_check_checkout":"~/config"
  }
}
```

Absent components say not checked; configured failures say unknown. In `--check`,
checkout/worktree observations run before STATE queries, disk/cache last. In sweep
mode disk/cache runs after activity; checkouts require `--check`. They share the
same global deadline/request ledger. Disk gets at most 120 remaining seconds;
Git/df commands get at most 10 seconds, du/cache commands 20 (or a project's
`timeout_seconds`), clipped to budget.

Primary status includes branch, HEAD, dirtiness and local tracking-ref divergence,
not live upstream freshness. NUL-delimited Git output preserves paths with spaces
or newlines. Worktrees are capped at 100; detached, missing, prunable and locked
entries are explicit. One cached query per repository observes at most 100 open
and 100 recently updated closed PRs. Mapping matches head repository **and** branch;
forks do not match by branch name alone. Prefer a unique current open match;
otherwise report a unique observed recent closed match. Incomplete/ambiguous
coverage stays unknown. No match is not proof of merge/deletion; no fetch/prune.

Disk compares `df -Pk` available KiB with the configured floor (default 50 GiB).
Below-floor output says Needs the human; nothing edits STATE or cleans up.
Optional `disk.projects` entries require nonblank `name` and `path`; optional `budget_gib`
is a positive finite number. Missing budget means size only, not a budget-health claim.
Projects are measured after `df`, before output rankings: one `du -sk` per resolved project
folder (including shared failures), at most 20 seconds each within the disk/global deadline.
Optional integer `timeout_seconds` (1-120) gives a large project more of that same deadline;
list slow projects last so they cannot starve the others. No retries.
Timeout/failure names the project and budget (if configured) with size unknown, never healthy.
When `du` exits 1 and every error is a permission denial, the project reports the measured
size as "at least N, coverage partial" with the count of unreadable paths (never their names).
A partial size over budget is reported over budget; under budget it stays a lower bound.
Any other `du` error keeps the size unknown.
An over-budget line names the project and asks its coordinator for an exact cleanup list;
it never proposes deleting paths in other projects. The coordinator of the project owning
shared machines leads this request, not another project's cleanup.
Only immediate output directories are candidates (max 100); files/child symlinks
are excluded and overlapping candidates deduplicated. Show up to five largest
`du -sk` measurements; omitted/failed coverage qualifies the ranking as partial.
Only configured caches are measured; missing caches say absent, not measured zero.

Cache inspection runs only fixed `make -s --no-print-directory -C CHECKOUT
cache-maintenance-check`. This trusts the operator-owned checkout/target, not
arbitrary configured commands. Exit 0 is not health: preserve not-installed,
never-run, failed last result and the reported timer/service details. A successful
last run does not assert timer health; unrecognized/non-systemd output is unknown.

## Output, checkpoint and failures

Default mode prints the sweep with a compact summary. `--since` overrides the
root's `.morning-last-run`; otherwise the window is the preceding 24 hours.
`--no-save` prevents advancing that checkpoint. Complete requested GitHub activity
advances it atomically; failed/incomplete activity retains its previous bytes.
This includes required tracked-series CSV inputs. Supplemental local health
unknowns cannot freeze the activity window. The sole enrichment exception is the
referenced-issues section: its 25-lookup/global-budget skips list every unchecked
`repo#number` and count as not checked, not failed, so they cannot trap the stamp.
A real read failure there still retains it; all other activity rules are unchanged.

`--check` reads STATE and writes `STATE-DRIFT.md` plus `STATE-DRIFT-folders.txt`
under the selected root, without changing the checkpoint. **`--check --no-save`
still writes these receipts**; the flag controls the sweep checkpoint only.
Writes use private same-directory temporary files and atomic replacement per file,
not a multi-file transaction. Failed folder-list publication is disclosed as
potentially stale. Missing STATE does not replace a prior receipt with a stub.

Check mode retains the existing bounded project-root old-folder advisory and
local document/closed-owner checks. Archive discovery uses `STATE-archive.md`, with
shared-root fallback; old `CLOSED-*.md` files are read-only migration inputs so history is
not lost, and are not new archive destinations. Archive reads are bounded and old-folder
walks at 10,000 entries; skipped coverage is unknown. This is not a disk scan. Budgets are word counts, the one
unit (STATE 1,600, COORDINATION 1,500, AGENTS 900, PEOPLE 700, lane prompts 800;
`!` above); archive closed lanes to `STATE-archive.md`.
PR check summaries are tied to the queried head commit; absent/truncated/mismatched
metadata is unknown. `checks=none` means no reported checks, not passing CI.

Exit 0 means the observation was rendered, **not** healthy or merge-ready.
Exit 1 means required input/publication failed; exit 2 means invalid CLI/config.
Failed commands show a bounded first stderr line with rate-limit (including
secondary), authentication, not-found or timeout classification. Credential/token
patterns and URLs are removed; raw stderr is never dumped. No retries or waiting
for rate limits. Report contents are private
project observations: keep them local; nothing uploads them. Run one coordinator
invocation per project at a time; atomic publication does not prevent lost updates
between competing writers. `--help` is offline and does not change files.

## Disk routine (end of day and weekly)

Use the wrapper's disk reading and any project-specific disk checks to report free disk,
configured project sizes and budgets, and the five largest lane folders with sizes, in private reports only. The
coordinator of the project that owns shared machines is the shared-resource lead: for an
over-budget project it asks that project's coordinator for an exact cleanup list; it
never cleans up another project. If no disk-check command exists, inspect only configured
roots manually; record observation time and mark missing commands, roots or measurements
unknown. Below the free-space threshold, add a **Needs the human** item; missing
thresholds or failed measurements are unknown, not healthy. Cleanup follows STATE's
exact-list approval rules; never infer deletion approval from a disk warning.

## Without a configured command

Morning sweep: re-check every open PR in STATE with
`gh pr view <n> -R <repo> --json state,headRefOid,statusCheckRollup` and note anything
merged, closed or red. Drift check: compare open PR state, head and checks and lane waits
with GitHub by hand; record an observation time and unknown queries in a local drift report.
