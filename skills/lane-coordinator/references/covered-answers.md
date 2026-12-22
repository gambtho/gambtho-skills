# Covered answers

Close a pending lane question only if the prompt's grant or a recorded decision covers
it in full. Common cases are publishing within the repository's PR rules, continuing
within approved scope, fixing in-scope review findings and routine sandbox approvals.
Check [the lane rules](lane-rules.md#reviews-delivery-and-reports) for exclusions. A
mixed or unclear question goes to the human. A covered answer grants nothing new and
is not a new owner decision or a reply to a tool dialog.

- **Instruction:** Send an owner instruction with `lane instruct` naming the question
  and citing the grant or decision with its source. The citation closes the lane's wait;
  the instruction is not a gate approval or a card answer.
- **Card answer:** Answer only if the gate lists your ID under `approvers` in the
  project's lane `config.json`. An unlisted gate is owner only. Always pass `--by`;
  never answer as the owner. If a remote reply is recorded as relayed for the owner,
  relay only what the owner already decided.

For a card answer, read status immediately before answering and pass that row's card
hash. If the card changed since you matched it to the rule, read it again.
Use `lane answer <task> "<answer citing the grant or decision and its source>" --by <coordinator-id> --expected-hash <card-sha256>`.
If delivery is uncertain, inspect it before acting; never resend or switch channels.
If the CLI refuses the answer or a flag, stop and tell the human; don't retry without it.

Record the question, action and citation in STATE. Tell the human in one line.
