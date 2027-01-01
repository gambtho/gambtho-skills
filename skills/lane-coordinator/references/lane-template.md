# Goal
<O<n>: the outcome this moves, in one line> | <Maintenance: what changes, in one line>.
Plan: "<design's goal sentence>" — <what the design rules out for this piece>.
Plan: "<owner's request>" (<date>) — <what was ruled out, if anything>. (Use this line instead for Maintenance.)

# Scope
<lane-id> — `<owner/repo>`: <short title>. Work in the assigned worktree from the delivered base; name any unmerged branch the work is stacked on.
Date authority: `date -u` on the host gives the current date and time. Dates in the prompt or inputs (deadlines, ranges) are task data, not today's date.
Read the project's AGENTS.md (its overlay), `<resolved package path>/skills/lane-coordinator/references/lane-rules.md`
(or, before the project migrates, its `lanes/COMMON-RULES.md`), the repo's
AGENTS.md and contribution guide, and any effort rules; use the shared workflow's
prompt-hash checkpoints. Publication follows COORDINATION.md; otherwise draft exact text.
Host: <chosen host>: <reason matched against the fleet file's roles; local if none matches>.
The host's `Worker` is `lane`; start and steer it through developerlanes. There is no manual fallback.
Context: <why, in a few lines; issue/PR links; what other lanes own and which PRs to stay off>.
In: <what the human will see or do in the human's current workflow, or infrastructure-only>.
Out: <explicit exclusions>.
Standing authority: <in-scope repairs; exact publication and sandbox grant>. Stop for
guarantee weakening, uncovered product decisions, publication beyond the grant and <stricter project stops>.
Budget: <elapsed minutes>; on expiry stop new work and report pending work and resume conditions, not ready.
Review tools and `pr-text` ship together; outside Pi read `<resolved harness-notes path>` and
`<resolved skills dir>/<name>/SKILL.md`. The repo's PR review bot is the one review round;
use one no-billing local review only when that bot is unavailable at the head or the prompt
names a special risk, and record why.
Steps: <audit/design inputs or approved plan and Task IDs>; before push run changed-module tests,
the repo's type check, lint and `git diff --check`. Full CI is the full-suite gate; use `pr-closeout`.
Complete closeout's bounded bot opportunity and final-head thread read before ready.
Resolve Git policy from project AGENTS.md, the COORDINATION.md repo row and repo rules; ask
on conflict. A method grants no push authority; the shared workflow carries the no-policy Git fallback.

# Done when
Product (pick one variant, delete the other):
- Outcome: <who> can <do what> on <which setup>.
- Tried by: <this lane, how> | <coordinator or the human after merge, how, on which machine>.
- The PR is a means, not the done line: one green PR at `pr-closeout`'s readiness.
Maintenance (no user outcome): one green PR. The report claims no outcome.
LOCAL or publication-held: local checks pass; report status and blockers, not a PR gate.
For easy-to-misread work, add `Owner's deciding words: <verbatim sentence> (source: <source>)` here, privately. Never copy owner quotes to a PR or add requirements the owner didn't ask for; label coordinator additions as such.

# Report location
One report at `<local report path>`, or ONE batched real blocker. Open with these three lines:
`Result: <2–4 words> — <one sentence>`, `Next: <one sentence, or "Nothing">`, and
`Not verified: <short list>`. Keep private text out of the lead. Under `# Details`, give the PR,
head, CI result at that head, readiness, launch base, worktree, changed paths, exact checks,
and closeout's bot-opportunity evidence. Give the product try result (`works`, `doesn't` or `not tried (why)`),
unverified outcomes, what the change gives the human and why existing mechanisms do not already cover it
(or say infrastructure-only). Mark each claim about another lane, host, person or
project **observed** (command or source) or **inferred**. A task started by `lane` with a PR
writes the evidence file the shared workflow describes, so `lane status` shows its readiness checks.
Then add **Notes for later**, one line each, marking any that block the current try
(product, docs or our skill); the coordinator files them by the skill's Notes for later rule.
List bulky outputs: path, size, safe to delete when; say none or mark unknowns.
End the report with **Candidate learnings** (up to 5 one-line review patterns, each with a source URL,
or `none`).
A finished or blocked lane writes no handoff. If a paused lane must be resumed by another
session, write `<lane-id>-HANDOFF.md` from the handoff template in the same location as the
lane's report (for example `reports/<lane-id>-HANDOFF.md`). After resume, replace stale handoff
facts and remove the handoff when the lane publishes a finished or blocked report.
A question card's final message repeats the question, recommendation and every choice key.
Parked stop/resume line: all current resume conditions and who decides (a person, or none
if automatic), first action, report.

<!-- Coordinator checklist before sending the prompt; delete from the delivered prompt.
- Goal cites an outcome or says Maintenance. Keep one Plan line: quote the design goal, or the owner's request and its date for Maintenance. Read the source first and name any relevant exclusions.
- Prompt agrees with the overlay, shared and repo rules on worktree, publication and stops; contradictions fixed first.
- Workers have no forge sign-in and receive only the base branch. Put assignments and issue text in the prompt or an input; never ask workers to fetch another branch.
- Where the project uses publishing, grant it in the prompt: commit everything and write the report before each publish request, then end the turn.
- Include only limits the owner approved; don't add stricter rules yourself.
- When test-merging two PRs before queueing, run the repo's check on the combined tree.
- Each limit says what it protects; sizes and times are estimates unless the human made them
  caps; stop rules name the failures that count; resource names fit the target host's rules.
- Standing authority names allowed paths and actions, never blanket approval; keep project stops, WIP limits and PR ownership.
- Never tell a lane to stop and ask with a question card for an in-grant step.
- Every bundled path resolved (harness-notes: Finding the package) and readable on the
  recipient host; remote inputs delivered.
- A decision brief was converted once into the canonical executable plan (Task IDs, owned
  files) before implementation.
- A lighter process only where the project approved it; checks, reviews, checkpoints
  and publication limits still apply.
- Host, worker and reason recorded in STATE's `What / report` cell. -->
