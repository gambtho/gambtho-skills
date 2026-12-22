# Background subagent collection

Allow **10 minutes of elapsed time per dispatch batch** (one wave of sibling calls,
or a single background call dispatched alone). Start the clock just before the
first call in the batch. A user-specified collection duration for the run replaces
this default for each batch; later calls in the same batch do not restart the clock.

Record agent IDs and poll with `get_subagent_result({ agent_id, wait: false })`
while continuing unrelated work. At the deadline, proceed with the results collected
so far. Mark each unfinished report late/incomplete and ignore later notifications
for it. Ending collection does not cancel the agent.

This budget is for collecting background Pi subagent reports, not a command timeout,
a whole-workflow deadline or the PR closeout bot wait.
