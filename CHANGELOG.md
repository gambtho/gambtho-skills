# Changelog

All notable changes to this package are listed here. Versions follow
[Semantic Versioning](https://semver.org/). Each release has a matching `v` tag.

## [0.3.34] - 2027-01-02

- The coordinator won't ask to merge a PR with 150 or more added product lines until the simplification review verdict is recorded for the current PR head. (#142)
- Coordinators check and name the source before asking someone to do work by hand or saying their data, credentials or setup are wrong. (#144)
- Review skills share one bundled runner. There's no separate `review-model` helper to install, and the README lists what each skill needs. (#145)
- If you call the lane review scripts, update callers to expect `0` for a completed review, `2` for invalid arguments or configuration, or `70` for an incomplete review instead of provider exit codes. `--model` accepts only an eligible configured model or the exact gateway review grant. Cold reads no longer filter by model family. The runner no longer reads `REVIEW_MODEL_SELECTED_MODEL` or `REVIEW_MODEL_REPO_ROOT`; use `--model` and `--repo-root` on the bundled runner instead. (#145)

## [0.3.33] - 2027-01-01

- Removed the experimental open-items ledger and its command and flags. Record waits in STATE and refresh live lane status and pending attention after a restart. The ordinary watch can still exit on an actionable lane change, and the retirement audit still checks STATE and explicit pins. (#134)
- Coordinator routines resolve yearless deadlines and STATE history across New Year. Recent missed deadlines stay overdue, and December history shown in January belongs to the previous year. `eod` and `weekly` no longer fail just because the closed-lane archive is absent or the coordinator folder isn't a Git worktree. (#130)
- The weekly prompt audit skips lane input files. Repositories can opt out of the weekly review-store check with `Review profile: none`. The coordinator guide explains what to give workers and what to check before treating an idle lane as healthy. (#135)
- Failed review reruns no longer leave a previous result looking current. PR closeout counts added lines once and keeps readiness facts in the report rather than a separate readiness JSON file. Package validation fails if it can't read the Git index to check tracked symlinks. (#136)
- The weekly review-store check and retirement audit read the same repository table. Both understand comma-separated repositories and aliases, and report malformed rows by line. Lane reports lead with `Result`, `Next`, and `Not verified`, with PR and test evidence under `Details`. (#137)
- `coordinator.py morning`, `eod`, `weekly`, and `audit` exit `0` for no findings, `1` for confirmed findings after successful reads, and `2` when evidence is incomplete. Failed reads don't hide findings already collected. Update callers that used `1` to detect failed reads; standalone `morning.py` and `asks.py` keep their existing exit codes. (#139)

## [0.3.32] - 2026-12-31

- Removed `jekyll-media-gallery` from both Pi and Claude Code. If you still use it, stay on `v0.3.31` or copy the skill out before upgrading. (#113)
- Overnight runs can start from and target a branch other than `main` with `base_branch` in `.pi/overnight-config.yaml`. They skip interactive review follow-up and check before starting that files written by the review skill are ignored. (#114)
- Polish reviews database migrations by default, leaves binary payloads out of its diff input, and no longer treats a Makefile alone as a sign of C or C++. It also reports a reviewer's `RETHINK` verdict without trying to fix it automatically. (#116)
- `implementation-plan` defaults to a decision brief unless an executable task plan is requested. `blindspot-pass` makes the review ledger explicit in its output. (#118)
- `improve` documents its Go and npm defaults and uses the project's own checks on other stacks. Frontend-only reviews include test and dependency findings, and reviews no longer pad the findings list. (#119)
- `change-explainer` uses the session and commits when implementation notes are missing and writes a reader's report, not PR text. `product-owner` no longer points to an unavailable acceptance workflow. (#120)
- Adversarial reviews report size and naming findings separately from their verdict on behavior. A second `REVISE` or `RETHINK` stops automatic plan revisions and returns control to the user. (#121)
- Coordinators check why an item is still open before asking someone to re-check it by hand. (#106)
- Coordinators wait for a decision on a questioned suggestion while unrelated approved work continues. They park lanes waiting on the owner and resume them when the answer lets work continue. Drafts stay tied to the owner's request, and review-fix follow-ups state the remaining review rounds and scope. (#112)
- Coordinator checks identify the same project whether `--root` is `.` or a named folder and recognize GitHub PR links with extra path segments, queries or fragments. Weekly guidance lists the output files and how to opt in to checking lane-review PRs; stacking requires explicit project permission. (#128)
- The coordinator's asks check uses GitHub's current review decision when available. Its fallback uses the latest approval or change request from each reviewer on the current head, so a later approval no longer leaves an earlier request blocking the PR. (#129)
- Larger lane changes get a separate simplification review. The owner sees the trade-off before requirements change; routine smaller fixes skip the extra pass. (#131)
- Coordinators load the retirement audit's detailed matching rules and examples only when running it. The audit and its cleanup approval rules are unchanged. (#132)

## [0.3.31] - 2026-12-30

- Claude Code lanes started on the controller hand PR publication and review-fix pushes back to the coordinator who started them, unless the project's rules explicitly allow direct publication. (#109)
- The lane-coordinator skill adds `review round <project>`, a repeatable whole-project review. It prepares reviewer inputs without starting lanes, then collects reports and cited GitHub evidence for verification and summarizes findings for owner decisions. The weekly check flags a missing or stale review date without starting a round. (#110)

## [0.3.30] - 2026-12-24

- The Claude Code monitor steps aside when the bundled Lanes wake is active in the session folder, avoiding duplicate attention readers. (#104)

## [0.3.29] - 2026-12-22

- Overnight runs stop on terminal failures and keep their starting branch across midnight. `improve` runs npm checks from the detected project directory and distinguishes an empty review from an incomplete one. (#99)
- Lane guidance uses `lane publish` under existing authority and includes issue text when workers can't read GitHub. Background review collection defaults to 10 minutes per batch without stopping the reviewers, and second-opinion and polish follow shared model fallback rules. Polish keeps unproven idiom rewrites report-only, overnight retries track the defect rather than the line number, and the README shows how to choose a published release tag. (#100)
- `coordinator.py watch` can exit on the first actionable lane or ledger change with `--open-items-root` and `--exit-on-change`. The initial ledger snapshot doesn't trigger an exit, and streaming remains the default. (#101)
- Coordinators read reports through `lane report` and record only facts they act on. PR and issue drafts stay in session scratch, and records link to published text instead of copying it. Prompt drafts stay available until task closure, when existing cleanup rules apply. Owner squash merges use an inline command pinned to the PR head. (#102)

## [0.3.28] - 2026-12-19

- Coordinators name the maintainer and tracking location when a gap belongs to another tool. Skipped checks stay open until the skill puts the check where the mistake happens or a tooling hand-off has an owner and tracking link. Retired rows record the disposition, evidence, and next step. Lane drafts are rewritten before exact-text approval, and coordinators don't resend when delivery is uncertain. (#90)
- Weekly checks and audits accept single uppercase lane prefixes such as `F`. JSON settings take precedence over the Markdown declaration; the default `W` and existing prefixes such as `docs-w` still work. The old-folder check recognizes the corresponding lowercase names, and bare lane IDs trigger the lane-coordinator skill again. (#93)

## [0.3.27] - 2026-12-19

- Lane coordinators keep approved work moving by checking for stalls every 30 minutes, verifying machine and tool facts before recommending actions, and keeping review follow-ups focused on the fix. Run the full suite before first publication, then targeted tests for review fixes without skipping required checks. (#87)
- Lane prompts and owner decisions now quote the linked design's goal and say what it rules out. Coordinators start only named, approved pieces without asking again; when none remain, they ask before starting more. Coordinators also acknowledge messages before running commands and close finished lanes in the same turn when existing gates allow it and no open PR or unpublished commits remain. (#88)

## [0.3.26] - 2026-12-18

- `retirement-audit` shows when each declared repository last had verified lane PR activity. Inactive repositories are advisory candidates only; when the audit can't establish the latest activity, it reports `not checked`. (#83)
- The weekly coordinator audit reads prompt history in batches and shows progress by stage. The morning sweep saves its place through the last complete slice, reports the rest as unknown, and resumes from that checkpoint. (#85)
- `/fix-pr` reads every page of check runs and annotations, including details for cancelled and startup-failed checks. PR snapshots mark failed check reads as incomplete even when some results came back. (#85)

## [0.3.25] - 2026-12-18

- Lane prompts now say to name stacked work explicitly and merge the unmerged branch into the lane worktree before starting.
- Coordinator reports distinguish failed reads and invalid disk-floor settings from confirmed results. PR snapshots handle large check lists, block drafts and report incomplete thread data. `/fix-pr` flags incomplete thread coverage and uses failing check-run IDs to look up annotations. Review helpers run from the selected repository and stop rather than fall back on cancellation.
- Open-items ledger v2 supports owner waits without a card, multiple prerequisites and close-after-merge follow-ups. For open PRs outside the merge queue, the view shows CI and review blockers or readiness for the owner. Queued PRs show queue status instead. Empty ledgers show when they were last written, and v1 ledgers still work.

## [0.3.24] - 2026-12-17

- `coordinator.py retirement-audit` lists unreadable and special report entries without withholding unrelated groups, and shows the largest old small groups without adding them to the approval checklist.
- The weekly routine checks the coordinator's own Claude memory for stale entries, duplicates and obsolete references.

## [0.3.23] - 2026-12-15

- `coordinator.py retirement-audit` lists inactive topic, closed STATE row and large report group candidates after reference checks. It prints an archive-first checklist without changing files or authorizing deletion.

## [0.3.22] - 2026-12-15

- Coordinators can pilot the open-items ledger alongside STATE, reload the complete set of waits and pending attention after a restart or compaction, and export current waits back to STATE before opting out. STATE remains the default.

## [0.3.21] - 2026-12-15

- Review and polish runs stay in their own worktrees. Polish edits in a clean worktree reserved for the run, stages only verified changes and commits nothing when there are no fixes. Neither workflow removes or prunes worktrees it didn't create, and polish checks the PR's SHA after fetching it from the given base repo.
- The media gallery builder refuses to build when the source folder is one of its own output folders.

## [0.3.20] - 2026-12-15

- Lane task and report guidance now separates assignments from results and names the owner of shared blockers.
- `coordinator.py open-items` checks a private `OPEN-ITEMS.json` without editing it. The view keeps parked items visible and distinguishes confirmed facts from unavailable evidence.
- Morning, end-of-day, and weekly routines check the ledger when present. Opt in with `watch --open-items-root <folder>` to stream changes on lane wakes and check PR queue membership every 15 minutes while the watch is running. Existing STATE files and watches without the option are unchanged.

## [0.3.19] - 2026-12-14

- The Claude Code attention monitor starts with the session instead of waiting for the
  lane-coordinator skill. It checks for a coordinator profile added during the session
  and starts following lane attention once the profile is available. If the follower
  exits, the monitor restarts it after a delay.

## [0.3.18] - 2026-12-14

- The morning sweep finds closed lanes named as the next actor in the packaged STATE table.
- `review-prs` keeps PRs with only bot activity eligible for review and reports when its open-PR list is capped.
- `overnight-improve` branches from the fetched `origin/main`, leaving unpushed local commits behind, and removes new untracked files when it rolls back a failed attempt.

## [0.3.17] - 2026-12-14

- The Claude Code attention monitor reads `Coordinator profile:` from the session folder's
  `COORDINATION.md` when no environment override is set. Start Claude in that folder so
  the monitor can use the existing profile without a per-machine environment setting.

## [0.3.16] - 2026-12-14

- The shared review framing asks what users can newly do, which existing path was considered
  and why it wasn't used, and what a change replaces or lets us delete. For feature work it
  also asks for each affected backend or platform to be assessed before the first PR, the
  smallest usable end-to-end path to ship first, and an end date for compatibility code.

## [0.3.15] - 2026-12-14

- Reviews and design passes now judge fit before details. A new shared reference,
  `references/review-framing.md`, asks first whether a change should exist, whether it's the
  simplest way, whether it fits the people and rules in force, and what it's working around.
  It also says to give reviewers context before checklists, and to take work back to whoever
  approved it when it runs well past its estimate. second-opinion-core, adversarial-review,
  implementation-plan, pr-closeout's coordinator check and the lane-coordinator lane rules
  point to it.

## [0.3.14] - 2026-12-13

- When a session runs the `lane-coordinator` skill, the plugin starts a Claude Code monitor
  that runs `lane wait --attention --follow`. Each attention item arrives as a notification and
  wakes an idle session. The monitor exits quietly without a coordinator profile, or when the
  installed `lane` has no `--follow` yet. The harness notes say to skip the separate background
  wait while it runs.

## [0.3.13] - 2026-12-13

- Task branches and pull requests are published with `lane publish`. Each project keeps a
  non-empty `private_words` list in its controller config, never in the repo, and the
  coordination template records where it lives and who approves changes.
- Lane reports take the launch base from `lane launch-base` as recorded, without claiming it is
  current. The coordinator delivers refreshed bases; lanes don't fetch or merge on their own.
- Lanes treat the host's `date -u` as today's date; dates in the prompt stay task data.
- Coordinator notes explain attention wakes per harness (Pi's wake extension, one background
  wait in Claude Code, a pending check elsewhere), and treat a wake summary as a prompt to
  reopen the PR or report, not as current status.

## [0.3.12] - 2026-12-08

- Approved multi-PR plans stay in a **Plans in flight** table in STATE until their last piece
  merges or the owner drops them. End-of-day trimming leaves the table alone, status replies
  name each plan's next unstarted piece, and the drift audit flags a missing table heading.
- Four more checks before telling: find what printed a refusal before relaying it, prefer a
  credential-free path to asking for a token, quote times from `date -u`, and have a prompt
  name the exact PRs that gate it.

## [0.3.11] - 2026-12-06

- End of day commits coordination changes and pushes only to a confirmed private
  remote. `coordinator.py eod` reports unpushed commits against the local upstream
  without fetching or pushing.

## [0.3.10] - 2026-12-06

- Lane reports separate passed checks from required failures, leave unverified causes unknown,
  and name who runs the next diagnostic check. Coordinators give one verified owner ask when
  needed and number only ordered owner procedures.

## [0.3.9] - 2026-12-06

- A reply the owner types into a lane's pane answers its question card without a receipt,
  decision-log entry, hash or reconfirmation. Coordinator answer limits are unchanged.

## [0.3.8] - 2026-12-03

- Lanes proceed without asking for steps their prompt already authorizes and accept the
  human's direct pane replies for in-scope approvals. Coordinators can close questions
  by citing existing authority; lanes repair unreadable cards themselves.

## [0.3.7] - 2026-12-03

### Changed

- PR closeout uses the existing independent review routes when the PR review bot is
  unavailable. Workers no longer need a local CodeRabbit CLI or sign-in. The CodeRabbit
  GitHub app still provides PR feedback, including in overnight wrap-up.

## [0.3.6] - 2026-12-01

### Added

- Weekly coordinator checks report each configured private review store's latest
  commit and recent merged PR count, and flag stale or unreadable stores.

### Changed

- Lane reports propose reusable review learnings for coordinator-owned private-store
  maintenance. Lane rules now require targeted checks, bot-led PR review, explicit
  blocked readiness, and durable prompt delivery for busy lanes.

## [0.3.5] - 2026-11-30

### Added

- Review workflows use one deterministic routing contract for open-source and
  Copilot-only repositories, with ordered fallback, cross-family reviewer filtering,
  exact-model execution, and model-identity receipts. (#20)

### Changed

- Lane review scripts now prefer the installed review-model helper, preserve the same
  fallback contract when it is unavailable, and report incomplete coverage for unknown
  availability or identity mismatches. Codex retains its exact requested model while
  recording `model_observed: false` when its output does not expose an observed identity.

## [0.3.4] - 2026-11-29

### Changed

- Lane-coordinator guidance delegates lane mechanics to the bundled coordinator contract,
  and its audit reads canonical, legacy and mixed archive history.

### Fixed

- `coordinator.py watch` recovers from expired cursors, accepts warning output before JSON,
  tolerates odd changed rows with missing text, and records bounded failure diagnostics.
  (#18)

## [0.3.3] - 2026-11-29

### Changed

- Lane coordination now uses the bundled `lane` worker workflow only. Legacy Herdr
  launch, messaging and handoff support was removed. Finished or blocked lanes write
  one report; a handoff is only for a paused lane that another session must resume.
  Held instructions are delivered through `lane instruct` before outward steps. (#16)

### Fixed

- `coordinator.py watch` allows a slow first `lane wait` read to save its cursor, then
  exits loudly after three consecutive failed reads instead of retrying silently for
  hours. Invalid output cannot poison the saved cursor. (#15)

## [0.3.2] - 2026-11-29

### Added

- `scripts/coordinator.py watch` keeps a per-coordinator cursor, wakes on lane
  changes that need the coordinator, retries transient waits and stops after a
  bounded duration. Coordinator rules keep the watch running in the background
  and restart it after exits, starts, restarts and compaction. (#12)

### Changed

- Coordinator guidance checks recurring lane, time, command, permission and deferred-
  decision edge cases where those decisions are made. Merge-readiness output now
  includes review states, bodies and unresolved review-thread comments since the last
  push, and reports incomplete thread coverage instead of treating it as complete.
  Private review profiles remain coordinator-owned. (#13)

## [0.3.1] - 2026-11-28

### Fixed

- `coordinator.py audit` ignores old prompts after a coordinator folder move by
  using each prompt's last Git commit date, gets retired names from the fleet file
  and `--stale` only, and accepts angle-bracket placeholders in launch templates.
  `--prompt-days` widens the seven-day prompt window. (#9, #11)

## [0.3.0] - 2026-11-28

### Added

- `lane-coordinator` has one shared base for coordinators. `references/base-rules.md`
  holds the coordinator rules and `references/lane-rules.md` the lane rules. Lanes get
  `lane-rules.md` as it is. A coordinator adds only a project overlay. SKILL.md says
  what lives in the skill, in a fleet file (its path is a parameter) and in the overlay.
  (#6)
- `scripts/coordinator.py`: `morning`, `eod`, `weekly`, `audit` (drift as `file:line`
  rows) and `now` (UTC). `scripts/asks.py` re-checks a PR's live state and every review
  since the last push before anyone is asked about it. (#6)
- Templates for the `CLOSED-<month>.md` archive and the fleet file. (#6)
- A lane rule for Claude Code lanes: don't end the turn while builds, test runs, CI
  waits or reviews are still running in the background. Wait in the foreground with a
  bounded poll (about 9 minutes per call) and repeat until the work finishes. (#7)
- A coordinator rule for reading a lane you can't see. Check its status and question
  cards first, and check `instruction-status` for a held instruction. Ask the human to
  look at a pane, not to paste. (#7)

### Changed

- `references/common-rules-template.md` is now `references/lane-rules.md`. (#6)
- The lane prompt template ends in `# Report location`. STATE has a word budget instead
  of a line target, and `morning.py` no longer checks a line count. (#6)

### Fixed

- `codex-review.sh` exits 69 when Codex exits 0 but bwrap couldn't set up Codex's
  sandbox, for example under AppArmor on Ubuntu 24.04. Before, that run passed as a
  review that had read no files. The error says how to fix the sandbox. The script
  doesn't retry or weaken the sandbox. (#5)

## [0.2.0] - 2026-11-26

First release as its own repository. The skills and prompts are unchanged from
`ai/marketplace/plugins/my` in [gambtho/dotfiles](https://github.com/gambtho/dotfiles),
with their history.

### Added

- A Claude Code plugin marketplace (`.claude-plugin/`) with one plugin that
  loads all 15 skills. Prompts stay Pi-only.
- `make check`: package validation, `claude plugin validate`, Bats and Python
  tests, and ShellCheck, run in CI on pull requests and on `main`.
- `scripts/validate`: frontmatter, the Pi inventory in `package.json`, the
  Claude Code manifests, tracked symlinks, and one version across
  `package.json`, `.claude-plugin/plugin.json` and this file.

### Changed

- The package is named `gambtho-skills` (was `my`).
- Prompts and the lane-coordinator skill find bundled files from the installed
  package instead of a dotfiles checkout.
