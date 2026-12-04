# When Doorman says no: every code

A refusal has `"status": "denied"`, a `code` and a `reason` that says where to change it (exit code 3;
401 for a key that doesn't work). What to do per code:

| code | meaning | what you do |
|---|---|---|
| `unauthenticated` | the key is missing or was revoked | stop; tell the owner (new key: owner app, More → Agents). Don't look for credentials |
| `paused` | the owner paused all agents | wait and try again every few minutes (see below) |
| `key_paused` | your key alone is paused; waiting doesn't end it | stop; tell the owner what you were doing; only they resume the key (More → Agents) |
| `session` | the session isn't yours, or isn't on that task | `doorman session clear`, or claim the task first |
| `session_ended` | the owner ended this session | stop the errand and report |
| `task_active` | you hold a task; finish it first | `doorman report <id> …` |
| `task_closed` | the task ended (lease ran out, or the owner closed it) and has its report | put what you did in your reply to the owner |
| `invalid` | a parameter or argument is wrong; `reason` says which | fix it (`doorman help <name>`) |
| `unknown_tool`, `unknown_read`, `unknown_plugin` | no such name | use the name the reason suggests |
| `plugin_disabled`, `tool_disabled`, `plugin_read_only` | the owner switched it off | don't work around it; tell the owner if you need it |
| `role` | your role may not do this (actor, reader) | work from records, or tell the owner |
| `setting`, `setup_off` | a setup change only the owner may make | tell the owner what to change |
| `quarantined` | held back by the injection guard | don't fetch it another way; tell the owner which item |
| `busy` | HTTP 429, exit code 2: a long text is still being scanned for prompt injection; `retry_after` says for how long | wait that many seconds, then the same read again: it answers at once. Don't fetch it another way. In `search`, only that source is left out (`sources`) |
| `pseudonym` | a send would carry a placeholder's hidden text | leave the placeholder out, or leave the send to the owner |
| `not_allowed`, `bad_ref` | a ref that can't be used here (or doesn't exist, or an expired upload) | use a ref from a read or a fresh upload |
| `rejected` | the call failed: the service didn't accept it | don't retry it another way; stop and tell the owner what you were doing |
| `too_large`, `too_many` | an upload over the limit, too many open questions | make it smaller; wait for the answers |
| `irreversible`, `not_yours`, `owner_only`, `already_undone` | `doorman undo` can't undo this one | tell the owner the entry id; they can revert it in Doorman |
| `not_found` | no such id for your key | check the id (`doorman journal`, `doorman tasks`) |

Exit code 1 means the command didn't reach Doorman at all (`doorman unreachable`, or no
`DOORMAN_TOKEN`); 2 is a mistake on your side (a bad field, a file that isn't there) or an error answer;
3 a refusal. Reading a held-back item (`doorman meta` on it, a list with one) is not an error: exit 0.

Exit code 1 with `no answer from doorman` is different from `unreachable`: the request was sent, so it
may have been carried out. `doorman call` asks again by itself with the call's key; when it gives up it
prints that key, and `doorman call … --key <key>` gets the answer without running the call twice.
