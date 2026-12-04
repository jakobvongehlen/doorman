# Search in detail: what a hit carries, calendars and chats, how words match

The core of the skill has the command and its filters (`doorman search <words> kind=… since=…`). This is
the rest.

Calendars are in it from two years back to a year ahead, one hit per series (`kind=event`): its date
(and `since`/`until`) is the next occurrence, or the last one; it has `summary`, `start`, `end`,
`location`, `calendar`, `organizer`, and `recurring` with the number of `occurrences`. Its ref is what
`update_event`, `delete_event` and `respond` take (on Google, the whole series); for every occurrence in a
range use `doorman agenda`. CalDAV tasks come as `kind=task` with `list`, `due`, `priority`, `completed`.
WhatsApp comes as one hit per chat and day (`kind=chat`, `in=<chat name>`, `from=<sender>`), the passage
as `HH:MM Sender: text` lines; its ref is the day's first message (`doorman meta <ref>`), and
`whatsapp.messages chat=<chat_id>` reads around it.

What each kind of hit carries besides the passage: a mail its `id`, `subject`, `from`, `to`, `folder`,
`unread`, `attachments` and `deleted_on_server` when it's gone from the server (read it with `doorman read
<source>.read id=<id>`, an attachment with `<source>.attachment id=<id> part:=<n>`); a file its `path`,
`size`, `tags`, and for one an agent kept `made_by` and `based_on`; a note its `tags` or `category`. Mail
from security senders (login codes) is found by its subject only. A hit with `held: true` has no text: the
guard held it back (a likely injection, or hidden text in a PDF), and the owner can release it. Mail a
mailbox hasn't downloaded yet isn't in search.

Words match whole words, accents ignored, other forms of a word (`Rechnungen` finds `Rechnung`), and when
that finds little, parts of words (`steuer` finds `Einkommensteuerbescheid`) and close spellings (typos,
OCR misreads; `note` says when). If the owner switched on semantic search, it also finds things by
meaning, in any language (`deposit` finds `Kaution`). A hit found by meaning has `meaning_score`: how far
it stands out from the rest of the archive. From 3.75 it's a clear match; when fewer than three hits are
that clear, the closest ones (from 3.25) come after them, a guess worth a look, not an answer. A hit
without any of your words is marked `by_meaning`. Several words must all match; when nothing has all of
them, Doorman searches each word on its own and returns those hits with `matched: "any_word"` and a
`note` with the count per word. When a search still finds nothing, try other words: a synonym, the other
language, the sender's name. `sources` in the answer says how many hits each source gave; one whose read the owner switched off
isn't searched at all. The index follows each service within a few minutes, so for something that
arrived a minute ago ask the service itself (`doorman recent`, `mail.search`).
