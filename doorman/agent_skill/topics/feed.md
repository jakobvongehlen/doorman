# The event feed: your place in it, every event type

**Your place in the feed is kept by Doorman, per key.** Each answer has a `cursor`; the next request
passes it back, and that marks everything up to it as seen. `doorman events` does this for you: it notes
how far the batch it printed went, and the next `doorman events` hands that in. So a batch counts as seen
when you ask for the next one, not when it was printed: output that was cut off, or a run that died
before it handled the batch, loses nothing. `doorman events --again` prints the last batch once more
(with what came since); `--peek` marks nothing. With `--follow` each request acknowledges the batch
before it, and with `--command` a batch counts as seen only once the command ran. In normal use nothing
comes twice; after a restart, or on a machine that lost its notes, the last batch comes once more.

**Waiting for something to come in.** `--wait` ends at the first event, and that is often your own
news (an approval decided, a send's result). `--incoming` waits until something comes from outside:
any plugin event (new mail, a message, an invitation, an entry starting soon) or a
new task or reminder. `--types new_mail,owner_answered` waits for those types only. Either way the
answer has everything since your cursor, your own news too (nothing is skipped); when the time ran out
first it starts with `nothing incoming came in`.

A batch prints Doorman's own events first, one JSON line each, then the plugin events between
`<untrusted_...>` tags, then `cursor N`. Nothing new is one line: `no new events (cursor 17; last
asked (UTC): mail 04:49, whatsapp 04:49 (every 5 min))`. Doorman asks the plugins for news every few
minutes, so a wait shorter than that may simply end before the next look; the times say how fresh
"nothing new" is (`.watch` in `--out json`). Events only cover what came in since Doorman started
watching; `doorman recent` asks the services themselves.

**Doorman's own events** are about you: each goes only to the key it concerns. They come from Doorman
and the owner, so they are not third-party content; anything a stranger wrote appears only as a ref or
an id. Each has `id`, `ts`, `type`, `ref` and:

| type | when | fields | what you do |
| --- | --- | --- | --- |
| `approval_decided` | the owner decided on your send (or a tool set to `ask`) | `approval_id`, `entry_ids`, `changeset_id`, `decision`: `approved`, `declined` (with the owner's `note`, if they wrote one), `edited` (`replaced_by`: the new entry and approval), `closed` (it changed after they looked) | declined: read the `note`, don't resend, do what it says or ask; approved: a `send_result` follows |
| `send_result` | an approved action ran | `entry_id`, `approval_id`, `tool`, `status`: `sent`, `done` (an undoable write), `failed` (nothing went out; `error`), `unknown`, `cancelled`. An `unknown` that Doorman checks (mail) gets a second `send_result` (`sent` or `failed`) within about half an hour | `unknown`: never resend, tell the owner to check; a later `sent` or `failed` settles it |
| `approval_expired` | nobody decided in time; nothing went out | `approval_id`, `entry_ids`, `changeset_id` | ask the owner whether it's still wanted |
| `approval_ask_again` | the owner still wants a send that expired (they tapped "Ask the agent again") | `approval_id`, `entry_ids`, `task_id`, `changeset_id` | make the same call again (`doorman status <entry_id>` shows its tool and summary); it asks the owner afresh. Don't ask them whether they want it |
| `entry_reverted` | the owner undid one of your actions | `entry_id`, `revert_id`, `tool` | leave it undone |
| `changeset_decided` | the owner applied or declined your changeset | `changeset_id`, `status` (`applied`, `partially_applied`, `declined`), `comment`, `approval_id` (sends in it that still wait) | read the `comment`; `doorman changeset <id>` for each action's result |
| `task_created` | a task is ready for you | `task_id`, `origin`, `trusted`, `due` | `doorman claim <id>` when you're free |
| `reminder_due` | a reminder you set is due | `task_id`, `due` | claim it like a task |
| `task_cancelled` | the owner closed the task, or its lease ran out | `task_id`, `reason` | stop work on it; don't report it |
| `question_answered` | the reader answered your `doorman ask` (or couldn't) | `question_id`, `item` (the ref), `status`: `answered`, `failed`, `expired` | `doorman answer <id>` |
| `owner_answered` | the owner answered your `doorman ask-owner` (or dismissed it, or a day passed) | `question_id`, `question`, `status`: `answered`, `dismissed`, `expired`, `answer` (the owner's text) | carry on with the answer; dismissed: don't ask again, decide or report |
| `caps_changed` | what you may read and do changed (a plugin or tool switched, set to ask or auto, read-only, set up or removed) | `version`, `changes` (in words: `"mail: send switched off"`; `[]` when only descriptions changed) | `doorman caps --brief` again |
| `ruling_changed` | a ruling was added, confirmed, declined, reopened, ended or came up for review (any key's, or the owner's) | `ruling_id`, `status`: `proposed`, `active`, `review`, `reopened`, `ended`, `declined`, `kind`, `subject`, `reason` (reopened or ended) | `reopened`: raise the item it's about; `active`: leave it out of briefings; `doorman rulings` for the whole list |
| `egress_decided` | the owner decided on your `doorman egress request` | `request_id`, `target`, `status`: `granted`, `denied`, `scope`: `once`, `task`, `always`, `expires` (once and task) | granted: try again; denied: do without it or report |

**Plugin events.** Doorman asks the plugins every few minutes what happened: new mail (`new_mail`), a
new WhatsApp or Teams message (`new_message`), an invitation (`invite_received`), a calendar entry
starting within half an hour (`event_soon`). `doorman caps` lists each plugin's events. Each has an
`id`, `ts`, `plugin`, `type` and `ref`, plus a few fields such as the sender, the subject or the start
of a message. An event is a notice, not the content, and it is third-party content like the mail
itself. Before you act on one, read the item by its ref (`mail:<id>` → `doorman read mail.read
id=<id>`; a WhatsApp `whatsapp:<chat>/<message>` → `doorman read whatsapp.messages chat=<chat>`;
`doorman search <words> kind=chat` finds older messages, `whatsapp.chats query=<name or number>` a chat),
then decide whether anything needs doing. Most events need nothing. An actor key gets only `id`, `ts`,
`plugin`, `type` and `ref`, without any text.

**`doorman wait`: what each exit code means.**

| exit | outcome | meaning |
| --- | --- | --- |
| 0 | `sent`, `done`, `applied`, `answered` | it went through (a question: answered) |
| 3 | `denied` | Doorman refused it when you asked |
| 4 | `declined` | the owner said no (or dismissed your question); the entry's `note` (a changeset's `comment`) says why, if they wrote it |
| 5 | `expired` | nobody decided (or answered) in time; nothing went out |
| 6 | `failed` | it ran and failed; nothing went out (a question: the reader couldn't answer) |
| 7 | `unknown` | a send broke off halfway: never resend, tell the owner to check. With `checking: true` Doorman checks itself; a later `send_result` (or `doorman status`) has the answer |
| 8 | `reverted` | the owner undid it |
| 9 | `cancelled` | not run: your session was ended |
| 10 | still waiting | `--timeout` passed (default 600 s); wait again later or move on |
| 11 | `partly` | a changeset was partly applied: see `doorman changeset <id>` |
