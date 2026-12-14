# Review framing (shared reference)

Start here before reviewing a change, design or plan.

## 1. Judge fit before details

Before checking correctness, answer these questions and put the answers first:

- **Should this exist?** Does it serve the stated goal, or could the goal be met by not building it?
- **Is it the simplest way?** Could an existing path, tool or a smaller change do the job? What could be deleted instead?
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
