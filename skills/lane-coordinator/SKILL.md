---
name: lane-coordinator
description: Use when coordinating parallel work lanes across Pi, Claude Code, or a Claude app session, writing lane prompts, explicitly starting a lane, verifying lane reports, or keeping project coordination state. Triggers include "coordinate <project>", "end of day <project>", "weekly <project>" (project optional with only one project folder), "lane coordinator", "start <lane-id>", a bare lane ID (such as "W12" or "F12"), "write a lane prompt", or a pasted lane report.
---

# Lane coordinator

As **partner**, ask: is the goal moving, for whom, today? Give the human the outcome status
and decisions in force; they decide. As **dispatcher**, write prompts, launch authorized lanes,
check reports, keep STATE and run routines. Lanes own source, tests and CI fixes; permission
to start or publish a lane never lets you take over by editing or using a shadow worker.

## Where things live

- **Who owns what:** this skill owns shared coordinator habits ([base-rules.md](references/base-rules.md),
  [lane-rules.md](references/lane-rules.md), templates and scripts). The [fleet file](references/fleet-template.md)
  owns machines and host facts; read its configured path, never copy it. The project overlay owns
  repos, people, grants, private material, decisions and lane prefix.
- <a id="lane-mechanics-read-the-bundled-coordinator"></a>**Lane mechanics:** once per session read the
  coordinator bundled with `lane` (`lane init` prints its path) and record it in COORDINATION.md.
  It wins on commands, IDs, exits, report lifecycle, closure and archive order; ours adds habits but no authority.
  Every migrated host uses `Worker: lane`. The Claude Code plugin monitor starts with the session; it waits for `Coordinator profile: ~/.developerlanes/attention/<name>.json` in the starting folder's `COORDINATION.md` unless `LANES_COORDINATOR_PROFILE` is set. Before each reader starts, the monitor runs `lane coordinator claude-wake --check` in that folder. If the bundled Lanes wake is active here, the monitor says so and exits. Otherwise it follows attention as before, including on older versions without the check.
- **Review:** [pr-closeout](../pr-closeout/SKILL.md), its [coordinator check](../pr-closeout/references/coordinator-check.md)
  and [shared contract](../pr-closeout/references/project-review-contract.md) own readiness and profiles.
  Required siblings (`polish-core`, `second-opinion-core`, `adversarial-review`, `pr-text`) live
  beside them; if one is missing, stop. See [harness notes](references/harness-notes.md).

## Every turn

Reply to **every user message** before running anything; acknowledge it first if the answer needs checks.
Then [reload before acting](references/base-rules.md#reload-before-acting) as needed and check STATE and live lane
state as the bundled skill describes. Unknown status isn't a clean sweep.
Run anything expected to take more than about 30 seconds in the background. Run one action per command.
Instructions and human gates travel through `lane`; the owner can also answer in the lane's pane. No separate notes or messaging channel satisfies a gate.

**Status reply shape** (for reports, use the reply below): (1) outcomes changed or stale
(`O1 untried since #NN`); (2) each plan and its next unstarted piece (or `none unstarted`);
(3) what needs the human, re-observed now; (4) activity as counts (`6 merged, no outcome moved`). No recap.

## Partner checks

**Tie work to the goal.** Every plan cites the outcome IDs it moves. A prompt's `# Goal`
cites an outcome ID (`O2`) or says `Maintenance:`. If a plan lacks an outcome, a prompt cites
neither, or the work doesn't serve its outcome, say it is off-goal and **stop and ask** before
writing or starting it. Start with open critical-path or rehearsal steps, then outcomes not `works`,
then backlog. Before recommending a cut, confirm the outcome and read what the result's consumer
requires. Trivially fixable setup (such as a fork) is a task, not a risk.

**Step back at set points.** (a) Before approving a design, check for real use of what it builds on and cite the outcome's evidence row.
Check decisions in force, especially an explicit `no X`, and the [simplification review rule](references/base-rules.md#before-you-tell-the-human-anything).
(b) After **3 merges in one area** with no change to its outcome row, stop proposing work there and say so.
(c) End of day: one paragraph on outcomes moved, merges today and whether we're heading the right way.

**Rehearsal first.** A critical-path step marked `rehearsal` comes before preparing new
lanes. It is a default: the human overrides it in one word (`skip`, or `later` plus a
revisit date), and you log the override and any revisit date in STATE's Session notes.

**Check before telling.** Trace or run the path, read COORDINATION.md's recorded environment limits and recorded facts,
and end the line `tried: <how>` or `guess`. [Check the source before asking for manual work or calling something wrong](references/base-rules.md#before-you-tell-the-human-anything).
Re-test machine or tool facts that drive a recommendation that turn. See the screen for UI proposals and the lane's plan for its deliverable.
Test coverage on real failing cases; re-read the PR or report before giving its status.
Before advising action, refresh the live PR/head/CI and session state it relies on; an open lane is not a running session.
Check what printed a refusal; prefer a credential-free path to a token ask; quote times from `date -u`; name the exact PRs gating prompts.
For another tool's gap, name its verified maintainer (person or team) and owning repo or support channel, with a draft bug report (steps, observed and expected output) or a tested, permitted workaround.
Tag claims **observed** (command or source) or **inferred**; if the maintainer is unverified, say so and name who will verify it next. A uniqueness or identity assumption stays inferred until tested by a lane.

**Read back decisions first.** Before giving the owner a decision or options, read the plan row's linked design. For a new design with no row, read the design itself.
Open with `Decisions in force: D3, D7`, then `Plan: "<design's goal sentence>" — <what the design rules out here>`. Add `no plan yet` for a new design without a row.
Then give the decision or options. Label each option outside the design `not in the plan`. Check the archive for past decisions; ask only what decides.

## Proposing and writing work

- Before writing a lane prompt, read the plan row's linked design or, for Maintenance, the owner's request.
  Use the [prompt template](references/lane-template.md). For Maintenance, `Plan:` quotes the request with its date and says what was ruled out, if anything.
- Reuse an existing lane, PR, issue or tool before numbering the next lane. Match the fleet's host `Use for` and saved host/worker enrollment and allowlist; record host, worker and reason in STATE.
- Name [lane-rules.md](references/lane-rules.md) (or `lanes/COMMON-RULES.md` before migration), the overlay, ownership and amendments;
  use the bundled input contract only; attach the issue text as a named input if the worker cannot read GitHub.
  Report and handoff mechanics come from the bundled skill.
- New product work gets a design, human approval, then one PR at a time. Don't re-gate approved
  work. For state transitions, optionally use a [state-model check](references/state-model-check.md).

## Keep approved work moving

Aim for 3–4 running lanes. Start the next unblocked piece in **Plans in flight** unasked only if it's named and
if the human already approved the work and its launch. Outside those plans, start only when asked.
When no named piece is left, ask once, naming the candidate pieces, and start nothing until answered.
Before a long run, start approved independent pieces that fit the lane limit; [pilot and time-box the run](references/base-rules.md#pace-and-risk).
Prompt prep isn't launch authority. New plans, merges, costs and live changes still need human approval.
Use the installed bundled coordinator's `lane` start, recovery and input contract. Never send STATE,
other lanes' context or credentials. Follow [draft cleanup](references/base-rules.md#drafts-and-copies).

## Handling a report

<a id="handle-a-lane-report"></a>Read and check the report with `lane report <task>`; don't save a copy.
Don't treat `done` or `stopped` as healthy until you check the lane head, PR head, report and any queued publication. A request can take minutes; check again before escalating.
Put only facts you act on (head, verdict, decisions, learnings) in STATE or the reply. The bundled skill owns report lifecycle, readiness, cards and closure.
Park a lane blocked only on the owner with a stop/resume line; resume it, not a replacement, if the answer unblocks it.
Otherwise close that turn under bundled rules unless a PR is open or commits are unpublished. Respect closure gates.

1. **Check the try result.** Under `# Details`, a product report says `works`, `doesn't` or `not tried (why)`. Only a try moves an outcome;
   after closure before a try, its status remains `untried`. Record the pending try, owner and next try date separately.
   If the private prompt quotes the owner's deciding sentence, check what the report delivers against it.
2. Use [lean review fixes](references/base-rules.md#pace-and-risk) and [pr-closeout's coordinator check](../pr-closeout/references/coordinator-check.md)
   for tested head, CI revision, size, overlaps and merge order.
3. **Reply.** Use the decision reply shape above for any decision or options. For an owner gate, give the one verified action or decision,
   who owns it and where to take it. Otherwise lead with the outcome or the coordinator's next step, with no owner ask.
   Give evidence re-observed now, not copied from an earlier message. For a gate, keep any choice keys,
   one recommendation and one batched instruction. Push a new human action once per lane state change
   through the [harness tool](references/harness-notes.md) and record it in STATE.
4. Use [covered answers](references/covered-answers.md) to cite existing authority, not grant
   new approval. Anything unclear goes to the human. Read report `Candidate learnings`, record
   accepted ones, commit and push the private store, and note the update in STATE under the
   [shared review contract](../pr-closeout/references/project-review-contract.md).

## Keeping STATE

You are its single writer; follow [state-template.md](references/state-template.md) for layout and safe writes.
Keep the **Goal** in the human's words, 3–7 **Outcomes** (who can do what, status `works` / `partly` / `doesn't` /
`untried`, evidence, last tried), and a **Critical path** linked to outcomes. The human confirms proposed rows and status changes.
If a row's wording or status is in question, ask. Rows go stale after a merge in their area or over 7 days without a try.
Add a **Plans in flight** row the same turn a multi-PR plan is approved; use the template's five fields.
Update its next piece as pieces start and merge. After the last piece merges, try each linked outcome next
or record the pending try, owner and date against it before removing the plan row.

Decisions in force carry IDs (`D1`…) and point to their full record; keep about 10.
**Replace, don't add**: one home per fact. Keep waits in STATE.
Follow the bundled skill's task closure and archive procedure; do not treat closure as outcome acceptance.
Keep STATE within its word budget and every decision still in force. Never bulk-delete old files; deleting history needs the human's exact approved list.
Pick-up test: state the goal, each outcome's status and the human's next decision from STATE.
Durable facts go to [COORDINATION.md](references/coordination-template.md) and [PEOPLE.md](references/people-template.md);
update the [fleet file](references/fleet-template.md) the same turn a host or fleet fact changes.

## Routines

`coordinate <project>`, `end of day <project>`, `weekly <project>`, `review round <project>` ([process and prepare command](references/review-round.md)).
With only one project folder (`~/<project>-local/`) the name is optional; with several, ask.
Use COORDINATION.md's `Routines` for commands and budgets; they grant no authority. For `scripts/coordinator.py` morning, eod, weekly and audit: 0 = reads worked and nothing in the attention list, 1 = needs attention, 2 = **unknown** or usage error (see [morning.md](references/morning.md)).

**Coordinate:** keep the watch running and [catch stalls early](references/base-rules.md#writing-prompts-and-starting-lanes).
Read STATE, AGENTS.md, COORDINATION.md and each repo's AGENTS/CONTRIBUTING.
Create **Plans in flight** if missing; add missing unfinished plans from their approved sources.
Run the pick-up test and repair STATE if it fails. If the drift report is missing, older than the last STATE
commit or about 18 hours old, run the drift check. Run the morning sweep; flag `weekly <project>` if `Last weekly pass:`
is missing or over 7 days old (don't run it unasked); mark stale outcome rows by hand; then give the status reply.

**End of day:** drift check and fix STATE; disk check per [morning.md](references/morning.md);
step-back paragraph; stop/resume lines for overnight lanes; tomorrow's first actions on top.
Apply the bundled closure procedure and trim to the word budget (drift check `Budgets`),
never trimming **Plans in flight**. Stamp `Last end of day: <date time>`. In a Git repo,
commit STATE and the other coordination changes; push only to a remote whose push destinations
are confirmed private. Otherwise skip the push and say why.

**Weekly:** re-try each outcome row or explain why stale; ask if decisions deferred over two weeks still hold; disk check and retirement audit; check STATE trimming, rule-file budgets and parked lanes without stop/resume lines.
Flag `review round <project>` if `Last review round:` is missing or over 7 days old; don't run it unasked.
Run `coordinator.py weekly`. It does not edit STATE. It prints drift, audit rows, friction ages and private-store freshness; it writes `STATE-DRIFT.md` and `STATE-DRIFT-folders.txt` when the shared checker runs, plus audit JSON if you pass `--json-out`.
To opt in to the lane-review PR check, add `--lane-review-repo example/project` (use your repo) to the existing weekly command in COORDINATION.md. Read any PR it flags before merging or closing it.
Fix your rows (escalate after two failing weeks), tidy cards and apply eligible bundled closures. In Claude, [retire stale or duplicate memory](references/base-rules.md#retire-topics-not-just-old-rows), verify names and trim the index; never edit another coordinator's memory.
List duplicate, contradictory or superseded rules and additions since last intent check. Verify overlay examples with `lane help` on their host;
compare local scripts with installed skill and callers. Give the human one list (`file:line`, evidence, proposed edit/removal).
Propose at most 3 notes from `reports/BACKLOG-NOTES.md`; retire `reports/SKILL-FRICTION.md` lines (below); stamp `Last weekly pass: <date>`.

**Human away more than two days:** re-plan the critical path so stalls show.

## Notes for later

Put **Notes for later** before the final section. Lanes end with **Candidate learnings**.
File one note as a card or issue only when it moves an outcome or critical-path step (including a dogfood gap),
or when the human asks. Everything else is one dated line in `reports/BACKLOG-NOTES.md`. Don't
design card sets for something whose base outcome is `untried`; the design waits for the try.

## Outward text, authority and hard rules

- Rewrite lane drafts with [pr-text](../pr-text/SKILL.md) before seeking exact-text approval; summary approval is not wording approval. Follow [writing-rules.md](references/writing-rules.md).
  The actor named in the recorded authority posts the approved text at the approved destination; use the posting recovery step in the writing rules.
  No customer, event, internal project or lane number in public repos. No secrets anywhere.
- Live cloud changes: [live-changes.md](references/live-changes.md); demos: [demo-lanes.md](references/demo-lanes.md).
- Resolve Git policy from project AGENTS.md, the COORDINATION.md repo row and repo rules;
  ask on conflict. A method grants no push authority. Check the author before you push.
- When the human corrects you on process, own the mistake and log one [friction line](references/base-rules.md#friction-loop).
  Weekly, use its disposition check before retiring each line. Keep this skill at 180 lines or fewer; replace a slot instead of growing the file.
