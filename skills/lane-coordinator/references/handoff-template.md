# <lane-id> handoff

Written only when a paused lane must be resumed by another session, under the project
folder (`~/<project>-local/…`), never `/tmp`. Finished and blocked lanes write only their
report. Local only; never commit it.

- Repo / worktree / branch: <owner/repo>, <path>, <branch>
- Base and HEAD: <base ref and SHA>, <local HEAD>; pushed? <yes/no>
- Canonical plan/task IDs and dependencies: <path, Task N, owners>
- Verified repo/profile/alias locations: <identity and loaded paths>
- Review evidence: <head/base, scope, working-content hash, profile content identities, method/resolved model,
  findings/dispositions, checks and unchecked coverage; changes since review>
- Private learning candidates/updates: <exact text and evidence; coordinator owns publication>
- PRs: <number, state, head SHA, CI on that head>
- Done: <what landed or is ready>
- Not done: <remaining scope, uncommitted or unpushed work and where it is>
- Bulky outputs: <path, size, safe to delete when; or none; unknowns explicit>
- Delivered inputs: <what was delivered and verified; delivery does not grant authority to run>
- Decisions and approvals so far: <what the user approved, with dates; execution authority's scope/source or approval still needed>
- Next step: <first resume action; if parked, all current resume conditions and who decides (a person, or none if automatic)>
- Gotchas: <hooks, flaky checks, files other PRs touch, anything surprising>

On resume, re-check git and GitHub state before trusting any of this. Remove the handoff
from the paused workflow after the lane publishes its current report and either finishes
or records a new pause with a freshly updated handoff.
