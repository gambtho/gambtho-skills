# Manual fixture: export the current waits, not a saved STATE

Use a disposable private coordinator folder, not registered work. This fixture exercises
[rollback](../../../../skills/lane-coordinator/references/open-items.md#roll-back-without-losing-waits),
which is a coordinator edit, not a CLI write operation. Use the live results below as
inputs; don't fetch these example identities or send, answer or pick up anything.

## Before cutover

```markdown
## Open lanes

| Lane | What / report | State | Next actor and action | Launch |
|---|---|---|---|---|
| W7 | Release trial | Waiting | Owner: answer old card | Manual |

## Needs the human

1. Answer the old release card on W7.
```

## At rollback

The old card was explicitly cancelled during the trial. Current STATE has the same W7
row, with `See gate-new` in its next-action cell, and new decision `D2: Keep the trial
manual`. `Needs the human` points to the ledger. The ledger now contains:

```json
{
  "version": 1,
  "items": [
    {"id":"gate-new","kind":"gate","subject":{"task":{"project":"example","number":7},"card_hash":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"},"actor":"owner","action":"Decide whether to run the trial"},
    {"id":"wait-merge","kind":"dependency","subject":{"waiting":{"project":"example","number":7},"requires":{"kind":"merged_pr","repo":"example/tool","number":42}},"actor":"coordinator","action":"Verify prerequisite merge","not_before":"2030-01-01T12:00:00Z"}
  ]
}
```

Live results: `gate-new` matches the pending card in the cursorless attention read;
`wait-merge` is unknown because the forge is unavailable. Neither has resolved.

## Expected after rollback

- W7 still has five cells and `Manual` as its launch identity. The next action links to
  the current human wait. `Needs the human` names the new decision and exact card hash,
  not the old card. `Waiting on others` preserves the prerequisite, actor, action, unknown
  evidence and resume time. Both waits are legible with no ledger lookup.
- `D2` remains in force. No stale STATE snapshot was restored.
- Check these facts with the mode and ledger still in place. Then keep the backup under
  another filename, remove `Open items: ledger`, and return the routine and watch commands
  to legacy mode. Rereading STATE and pending attention still surfaces the current card;
  unknown forge evidence did not disappear on cutover.
