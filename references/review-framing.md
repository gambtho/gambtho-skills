# Review framing (shared reference)

Start here before reviewing a change, design or plan.

## 1. Judge fit before details

Before checking correctness, answer these questions and put the answers first:

- **Should this exist?** What can users do that they couldn't do before, or do much more easily? Does that serve the goal, or could the goal be met without building it?
- **Is it the simplest way?** Which existing path or tool did you consider, and if you didn't use it, what specifically ruled it out? Could a smaller change do the job? What will this replace or let you delete?
- **Does it fit the people and the rules?** Check it against how the intended users actually work and against the decisions and constraints in force.
- **What is it working around?** If the change is hard, large or duplicated because of the existing design (for example, the same thing built twice for two backends), name that underlying problem. Fixing it may be the real work.

If one of the first three answers is no, or the fourth shows the real problem is elsewhere,
the verdict is RETHINK, however sound the details are. Say so in one
paragraph and don't go through the details.

## 2. Ask with context, not checklists

A review request gives the reviewer the goal, who it's for, the decisions and constraints
in force, and what already exists. Put any checklist after the open question, as "also
consider". A reviewer handed only a checklist checks the list and misses the point.

## 3. Watch proportion

Weigh size and new concepts against what users gain. When work runs past about 1.5x its
estimate, or a plan's merged pieces haven't changed anything for a user, stop and take it
back to whoever approved it. Don't keep going.

For feature work:

- Assess each affected backend or platform explicitly before the first implementation PR.
- Across multiple PRs, ship the smallest usable end-to-end path first. Add resilience and convenience later; don't merge inactive pieces that need the last PR to work.
- Set an end date for compatibility code: keep old records readable, but stop running the old machinery after the stated window.
