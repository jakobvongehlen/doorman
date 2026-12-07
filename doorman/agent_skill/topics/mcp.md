# Doorman over MCP: the tool for each command

If you reach Doorman through MCP tools (`caps`, `read`, `call`, `wait`, …; some clients prefix them,
e.g. `mcp_doorman_wait`) instead of the command, everything below still applies. Translate the
commands like this:

| Command in this skill | MCP tool |
|---|---|
| `doorman caps --brief` / `doorman help X` | `caps` / `caps` with `name: X` |
| `doorman read X k=v` | `read` with `name: X, params: {k: v}` |
| `doorman records …`, `doorman meta <ref>`, `doorman journal …` | `read` with `name: records`, `meta` (`params: {ref}`) or `journal` |
| `doorman call X k=v` | `call` with `name: X, args: {k: v}` (for `--wait N`, then `wait` with `for: <entry_id>`) |
| `doorman search …` / `doorman agenda …` | `search` / `search` with `agenda: true, start, end` (`invitations: true` for `--invitations`) |
| `doorman recent --since …` | `read` with `name: recent, params: {since, sources, limit}` |
| `doorman propose …` | `propose` with `title, actions: [{tool, args}]` |
| `doorman wait <id>`, `doorman status <id>` | `wait` with `for: <id>` (`timeout: 0` just looks) |
| `doorman status` (no id) | `read` with `name: status` |
| `doorman changeset <id>` / `doorman answer <id>` | `wait` with `for: changeset:<id>` / `question:<id>` |
| `doorman ask <ref> "…"` | `ask` with `ref, question` |
| `doorman ask-owner "…" --option …` | `ask_owner` with `question, options`; then `wait` with `for: owner-question:<id>` |
| `doorman egress request <host> --reason …` | `request_network_access` with `target, reason`; then `wait` with `for: egress-request:<id>` |
| `doorman events --follow` | `events`, called again with the `cursor` it returned as `after` |
| `doorman events --wait N --incoming` / `--types a,b` | `events` with `wake: incoming` / `wake: a,b` |
| `doorman tasks`, `claim`, `report`, `task renew`, `remind` | `tasks` with `action: list`, `claim`, `report`, `renew`, `remind` |
| `doorman rulings`, `rulings add …`, `reopen <id>`, `end <id>` | `rulings` with `action: list` (`all`), `add` (`kind, subject, said, senders, refs, words, reopen_if, reopen_words, reopen_on_attachment, note, review_days`), `reopen` / `end` (`ruling_id, why`) |
| `doorman upload <file>` | `upload` with `name, content_base64` |
| `doorman keep <file> --title … --based-on …` | `call` with `name: files.keep, args: {content, name, title, based_on}` (or `source: upload:<sha256>`) |
| `doorman undo <id>` / `doorman undo --task <id>` | `undo` with `entry` / `task_id` |

Exit codes don't exist over MCP: `wait` answers with the outcome (`status`, `done`, the owner's
`note`). `wait` and `events` hold on for at most 45 seconds; when they come back with nothing, call
them again. `doorman record` (reader keys) has no MCP tool.

**Without a shell, as a long-lived agent:** let a scheduled job (every few minutes) call `events`
and handle what's new: `task_created` → `tasks` `claim`; `approval_decided`/`send_result` → carry on
with that errand; `caps_changed` → call `caps` again. After every send, `wait` for its entry id.

A call whose answer never reached you: give `call` a `key` of your own making (any short text, new for
every call) and send it again with the same key and arguments. It runs once; the repeat gets the first
answer, marked `repeat`. Without a key, look at `read` with `name: journal` before you call again.

The topics of the skill come through `caps` with `topic: <name>` (`topic: topics` lists them).
