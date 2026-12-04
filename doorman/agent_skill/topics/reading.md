# Reading: the agenda, what's new, mail lists

`doorman agenda` asks each calendar (Google, CalDAV, subscribed feeds) for the range and merges
the entries: `start`, `end`, `all_day`, `title`, `location`, `calendar`, `plugin`, and `ref` plus `id`
or `uid` for the plugin's own tools (a feed's entries have none: they can't be changed); an invitation
also has `organizer` and `response` (the owner's answer, `needs-action` until they give one). `sources`
says how each calendar did; one that failed is listed there and the rest still come. A calendar's own
read (`doorman read google_calendar.events start=... end=...`) still works for one calendar.

**Dates and times.** `--from` and `--to` are dates (or date-times). `--to` with a date includes that
whole day: `--from 2026-11-09 --to 2026-11-09` is the 9th, `--from 2026-11-09 --to 2026-11-15` the week
to Sunday; a date-time `--to` ends at that moment. Without `--to` you get seven days. Every time in
`agenda` and `recent` comes in the owner's zone with its offset (`2026-11-09T10:00:00+01:00`), feeds'
times without a zone included; a whole-day entry has a date. Pass times back with their offset. As text
(without `--out json`) each agenda entry starts with `day` (`"Thu"`), and the one-line rows of `recent`,
mail lists and `search` have the weekday before the date (`Thu 2026-11-12 14:00+01:00`), so "Thursday" is
there to read; `--out json` stays plain ISO.

**What's new, latest messages:** `doorman recent` first, not one read per service. It asks every mailbox
(the inbox's newest mail) and chat service (each chat's newest message: Teams, WhatsApp) for what came
in since `--since` (a date or date-time in the owner's zone; default yesterday), in parallel, and
merges it newest first: `sent` (the owner's zone, with the offset), `plugin`, `in` (the chat or
folder), `from`, `text` (a chat message's start, a mail's subject), `mine` when the owner wrote it,
`unread`, `ref`, and `chat_id` (read the chat with `teams.chat_messages chat_id=…` or
`whatsapp.messages chat=…`) or `id` (`mail.read`). A mail row is shaped like a `mail.search` row too:
`subject`, and `from` as the list of addresses (a chat row's `from` is the sender's name), plus
`snippet`, `attachments` and `bulk`; so `.subject` and `.from[0]` read both. Items the guard held back
are listed under `held_back`, without their text.
`--sources teams,mail` narrows it, `--limit` caps each source (default 20); `sources` in the answer
says how each did. A chat counts once, with its newest message: read the chat for the rest. Your
event feed (`doorman events --all --peek`) has the same news as it came in, but only since Doorman
started watching; `doorman recent` asks the services themselves.

**Mail lists.** `mail.search` (and the mail rows in `doorman recent`) gives per message the headers,
`unread`, `attachments` (the names; `[]` for none), `snippet` (the text's first ~160 characters,
quotes left out) and `bulk: true` for mailing lists and newsletters (List-Id, List-Unsubscribe or
Precedence: bulk). `bulk:=true` keeps only those (`bulk:=false` only the rest); Doorman tells them apart by
their headers after fetching, so it looks through the newest 1000 messages that match the other
filters. That's usually enough to find "the mail with the PDF", a deadline or the
newsletters to archive without reading each message; `mail.read` gives the whole text. A row the guard
held back has only `id`, `ref`, `plugin`, `held: true` (and `quarantined`, `reason`): filter with
`jq '.data[] | select(.held | not)'`.
