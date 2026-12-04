# Looking back: status, the journal, undo

```sh
doorman status                              # what's still open: approvals, sends being checked, your questions to the owner, your task's lease
doorman journal --since 2026-11-07          # what you did, newest first, one entry per line (ts in UTC)
doorman journal --task 12 --out json        # one task's entries for jq: .entries[]
doorman undo 34                             # revert entry 34 (one of your own reversible changes)
doorman undo --task 12                      # every reversible change you made for task 12
```

`doorman status` without an id is the "what's waiting on the owner" list, one line each: your writes
that wait for their approval (or were approved and are going out) with `doorman wait <id>` next to
them, sends that broke off and that Doorman is still checking, your open `ask-owner` questions, and
the task you claimed with its `lease_until`. Looking doesn't renew the lease. `--out json` has them
under `.approvals`, `.checking`, `.owner_questions` and `.task`. The journal itself has only your
actions; their `status` says whether one still waits (`waiting_approval`) or how it ended.

Each entry says how it can be undone in `undo`: `doorman undo <id>` for your own reversible changes;
`can't: it left Doorman (a send)` for a send; `the owner's` for what the owner approved. An undo
puts the item back as the change found it and says what it put back, one line per entry (`entry 1
undone (revert entry 2): Moved “Axon Weekly” to Archive: undone, folder back to INBOX`; with
`--out json` in `.reverted[].undone`), so you can tell the owner without another look; it is itself a journal entry of yours (`kind: revert`) that
`doorman undo <its id>` reverses again. When the item was changed since by someone else, nothing is
forced: the answer lists it under `problems`. Sends, changes by the owner or another key, setup changes
and tools set to Ask me are the owner's to revert: tell them the entry ids. If a send was wrong, say so;
a correction is a new send, which waits for the owner.
