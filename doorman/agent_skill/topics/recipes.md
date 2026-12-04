# Recipes: replies, attachments, meetings, invitations, shared lists

**Reply to a mail.** Use `mail.reply`, not `mail.send`: Doorman addresses it from the mail
(Reply-To, else the sender; with `all:=true` the other recipients in Cc, the owner's own addresses
left out) and sets `Re:` and the thread headers. The owner sees the whole message on the approval.

```sh
doorman read mail.read id=<message id>
doorman call mail.reply id=<message id> body@/tmp/reply.txt          # all:=true  cc:='[...]'  attachments:='[...]'
```

`mail.draft_reply` takes the same arguments and leaves the reply in Drafts instead (undoable).

**File an attachment.** `mail.read` gives the attachment's ref; save it, then file the mail:

```sh
doorman call files.save source=mail:<message id>#1 path=Invoices/2026/
doorman call mail.move id=<message id> folder=Archive
```

`files.save` never overwrites (a taken name gets " (2)"); both are undoable.

**Reschedule a meeting with attendees.** Find it and the free time with `doorman agenda`, then
change the event itself:

```sh
doorman call google_calendar.update_event id=<id> \
    changes:='{"start": "2026-11-12T10:00:00+01:00", "end": "2026-11-12T11:00:00+01:00"}'
```

`caldav.create_event` without an `end` lasts an hour (a whole day for a date); the result's `end`
and `note` say so.

With people other than the owner on it, this is a send and waits for approval, and the calendar
notifies the attendees itself when it goes through (Google; CalDAV servers that do scheduling). Don't
also send them a mail about the move unless the owner asks for one.

**Answer an invitation.** An `invite_received` event, or an agenda entry whose `response` is
`needs-action` (its `organizer` is someone else), is an invitation the owner hasn't answered. List them
all at once, then answer one with `respond`:

```sh
doorman agenda --invitations                   # unanswered ones from today, 60 days ahead (or --from/--to)
doorman call google_calendar.respond id=<id> response=accept comment="Happy to, see you then"
doorman call caldav.respond uid=<uid> response=decline         # caldav takes no comment
```

`response` is `accept`, `decline` or `tentative`. It is always a send: the owner sees "Tells Dr. Jansen you
accept “Thesis meeting”, Tue 10 Nov, 10:00" and approves, then Google or the CalDAV server tells the
organizer. On Google an occurrence's id answers that one; its `recurring_event_id` answers the series.
On CalDAV the whole series is answered. Don't delete an invitation to decline it; `respond` says so
plainly. Changing an invitation's time or title is refused: they are the organizer's.

**Shared calendars and lists.** Writes to a calendar or task list others can see (a flatmates' shopping
list, a group project's calendar) are sends too, events and tasks alike: they wait for the owner, and
once they ran they can't be undone. `calendars` and `lists` reads say `shared: true` for those, and
`caps --brief` marks the tools (`[may ask the owner …: on a shared list]`). To take back such a task or
event, `doorman undo` is refused, and its reason names the call that removes it (`doorman call
caldav.delete_task uid=…`): a send again, so it waits for the owner too. Tell the owner both steps.
