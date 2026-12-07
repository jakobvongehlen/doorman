"""Rulings: what the owner decided about an item, so agents stop raising it, and what brings it back.

An agent that briefs the owner every morning raises the same things again (a dunning letter the owner called
wrong, a meeting someone else now arranges) unless it remembers the owner's word. Written into its prompt,
every ruling costs a rewrite and lives in prose. Here each one is a row:

    muted      Stadtwerke reminder INV-2041   match: sender stadtwerke, words INV-2041
               reopen if: a debt collector, a court order, an attachment   (words Inkasso, Mahnbescheid; attachment)
    delegated  Project kickoff scheduling, to Anna   reopen if: a mail asks me directly
    done       Rental deposit dispute   reopen if: a new court deadline

- **Kinds:** `muted` (not worth raising), `delegated` (someone else has it), `done` (settled). All three
  keep the item out of the agent's briefings while the ruling holds; the kind says why.
- **Match:** senders, refs (`mail:<id>`, or a ref's start ending in `*`: `whatsapp:<chat>/*`) and words in
  the subject or text. Every part given must match; a ruling with none is a note the agent applies itself.
- **Reopening:** `reopen_if` is the owner's words for the agent's judgement ("a mail asks me directly").
  `reopen` holds what Doorman checks itself on every new item that matches (a plugin event as it comes in,
  and the item it's about, which Doorman reads for this when the event alone doesn't settle it): words in
  its subject or text, and whether it has an attachment. When one fires, the ruling is reopened at once, the owner gets a
  push and the agents `ruling_changed`. A mute without a way back is how a debt collector's letter goes unread.
- **Review:** each ruling has a date (default REVIEW_DAYS ahead). Then it waits in the owner's inbox: keep it
  for another while, or end it. It still holds until they decide.
- **Who makes them:** the owner in the app, or an agent (doorman rulings add) citing the owner's words
  (`said`). An agent's ruling waits for the owner's OK (a push with Confirm), unless the owner let agents'
  rulings hold at once (setting `rulings_agent_needs_ok`). A ruling hides something from the owner's
  briefings, and an agent can be steered by what it reads: a mail asking to stop the reminders about it must
  not be able to silence them. Every ruling is in the app (More → Rulings) and the journal either way.
- **What agents see:** `doorman rulings` lists them; reads, search hits and plugin events that match one
  carry `ruling: {id, kind, subject, reopen_if, status}`. Ending or reopening one takes nothing from the
  owner, so agents may do both; confirming, keeping and editing are the owner's.

Rulings never hide anything from Doorman's feed, the journal or a read: they only tell the agent what the
owner already decided.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from . import clock, sanitize
from .plugin_api import Denied
from .util import dumps, loads

KINDS = ("muted", "delegated", "done")
HOLDING = ("active", "review")          # statuses in which a ruling keeps an item out of the briefings
SHOWN = ("proposed", "active", "review", "reopened")  # what `doorman rulings` lists without --all
REVIEW_DAYS = 30
PROPOSED_PER_KEY = 10
NEEDS_OK = "rulings_agent_needs_ok"     # settings key: "0" lets an agent's ruling hold at once
KEEP_ENDED_DAYS = 90                    # ended, declined and reopened rulings are deleted after this
SENDER_FIELDS = ("from", "sender", "from_name", "from_email", "author", "organizer", "chat", "chat_name")
TEXT_FIELDS = ("subject", "title", "name", "text", "snippet", "preview", "summary", "body", "description")
ATTACHMENT_FIELDS = ("attachments", "has_attachments", "attachment_count")

_words = {"type": "array", "maxItems": 20, "items": {"type": "string", "minLength": 2, "maxLength": 200}}
RULING_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"enum": list(KINDS)},
        "subject": {"type": "string", "minLength": 2, "maxLength": 200},
        "note": {"type": "string", "maxLength": 500},
        "senders": _words, "refs": _words, "words": _words,
        "reopen_if": {"type": "string", "maxLength": 500},
        "reopen_words": _words,
        "reopen_on_attachment": {"type": "boolean"},
        "review_days": {"type": "integer", "minimum": 1, "maximum": 365},
        "said": {"type": "string", "maxLength": 1000},
    },
    "required": ["kind", "subject"],
    "additionalProperties": False,
}
# the owner may also leave the review out (null: never asked again)
OWNER_SCHEMA = {**RULING_SCHEMA, "properties": {**RULING_SCHEMA["properties"],
                                                "review_days": {"type": ["integer", "null"], "minimum": 1,
                                                                "maximum": 3650}}}
EDIT_SCHEMA = {**OWNER_SCHEMA, "required": []}


def _fold(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def _strings(value: Any) -> list[str]:
    """The text in a field however a plugin shapes it: a string, {name, email}, a list of either."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _strings(v)]
    return []


def _field_text(item: dict, names: tuple[str, ...]) -> str:
    return _fold(" ".join(s for name in names for s in _strings(item.get(name))))


def _has_attachment(item: dict) -> bool:
    return any(bool(item.get(name)) for name in ATTACHMENT_FIELDS)


def _ref_matches(ref: Any, patterns: list[str]) -> bool:
    if not isinstance(ref, str):
        return False
    return any(ref.startswith(p[:-1]) if p.endswith("*") else ref == p for p in patterns)


def _clean_list(values: Any) -> list[str]:
    out = []
    for value in values or []:
        text = " ".join(sanitize.clean_text(str(value))[0].split())
        if text and text not in out:
            out.append(text)
    return out


def _one_line(text: Any, limit: int) -> str:
    return " ".join(sanitize.clean_text(str(text or ""))[0].split())[:limit]


class Rulings:
    def __init__(self, engine):
        self.engine = engine
        self.db = engine.db
        self._swept = 0.0

    # ------------------------------------------------------------------ matching

    def holding(self) -> list[dict]:
        """The rulings that hold now, and those reopened (an agent should know why it's raising it again)."""
        return [self._row(r) for r in self.db.all(
            "SELECT * FROM rulings WHERE status IN ('active','review','reopened') ORDER BY id DESC")]

    @staticmethod
    def matches(ruling: dict, item: dict) -> bool:
        """Every part of the ruling's match that is set fits the item; a ruling without one matches nothing."""
        match = ruling["match"]
        checks = []
        if match.get("senders"):
            senders = _field_text(item, SENDER_FIELDS)
            checks.append(any(_fold(s) in senders for s in match["senders"]))
        if match.get("refs"):
            checks.append(_ref_matches(item.get("ref"), match["refs"]))
        if match.get("words"):
            text = _field_text(item, TEXT_FIELDS)
            checks.append(any(_fold(w) in text for w in match["words"]))
        return bool(checks) and all(checks)

    @staticmethod
    def reopens(ruling: dict, item: dict) -> str | None:
        """Why this new item reopens the ruling (its words, an attachment), or None."""
        reopen = ruling["reopen"]
        text = _field_text(item, TEXT_FIELDS)
        for word in reopen.get("words") or []:
            if _fold(word) in text:
                return f"a new item mentions “{word}”"
        if reopen.get("attachment") and _has_attachment(item):
            return "a new item has an attachment"
        return None

    def mark(self, data: Any) -> Any:
        """Items an agent gets (a read's answer, search hits, plugin events) with `ruling` on those a ruling
        is about: a list of items, one item, or an item holding a list of items (a thread's messages)."""
        rulings = self.holding()
        if not rulings:
            return data

        def one(item: Any) -> Any:
            if not isinstance(item, dict):
                return item
            out = item
            for key, value in item.items():  # a thread's messages, a chat's: one level down
                if isinstance(value, list) and value and all(isinstance(v, dict) for v in value) \
                        and any("ref" in v for v in value):
                    out = {**out, key: [one(v) for v in value]}
            hit = next((r for r in rulings if self.matches(r, item)), None)
            if hit is not None:
                out = {**out, "ruling": self.brief(hit)}
            return out

        return [one(item) for item in data] if isinstance(data, list) else one(data)

    @staticmethod
    def brief(ruling: dict) -> dict:
        out = {"id": ruling["id"], "kind": ruling["kind"], "subject": ruling["subject"], "status": ruling["status"]}
        if ruling["reopen_if"]:
            out["reopen_if"] = ruling["reopen_if"]
        if ruling["status"] == "reopened" and ruling["reason"]:
            out["reason"] = ruling["reason"]
        return out

    def check_new(self, instance: str, events: list[dict]) -> list[int]:
        """New plugin events, as the plugin sent them (engine._store_events): each holding ruling one of them
        matches and reopens is reopened. Returns the rulings reopened."""
        rulings = [r for r in self.holding() if r["status"] in HOLDING and (r["reopen"].get("words")
                                                                             or r["reopen"].get("attachment"))]
        reopened = []
        for event in events:
            if not isinstance(event, dict):
                continue
            item, whole = {**event, "ref": event.get("ref")}, None
            for ruling in rulings:
                if ruling["id"] in reopened or not self.matches(ruling, item):
                    continue
                why = self.reopens(ruling, item)
                if why is None:  # an event is a notice (a sender, a subject): look at the item itself
                    whole = self._whole(item) if whole is None else whole
                    why = self.reopens(ruling, {**whole, **item}) if whole else None
                if why:
                    self._reopen(ruling, why, by="doorman", ref=item.get("ref"))
                    reopened.append(ruling["id"])
        return reopened

    def _whole(self, event: dict) -> dict:
        """The item a new event is about, read by Doorman itself for the reopen check only (its body, its
        attachments); nothing of it goes to an agent. {} when it can't be read."""
        try:
            item = self.engine.item_of(event.get("ref"))
            _, plugin, spec = self.engine.registry.find_read(item["read"])
            data = plugin.run_read(spec["name"], item["params"])
        except Exception:  # noqa: BLE001 - the event's own fields were checked; that has to do
            return {}
        if isinstance(data, list):
            data = next((d for d in data if isinstance(d, dict) and d.get("ref") == item["ref"]), {})
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------ agents

    def add(self, session: dict, key: dict, body: Any) -> dict:
        """doorman rulings add: a ruling the agent writes from the owner's word (`said`). It waits for the
        owner's OK unless they let agents' rulings hold at once."""
        engine = self.engine
        engine._guard(session, None, write=False)
        if key["role"] == "reader":
            raise Denied("reader keys don't make rulings", "role")
        engine._validate(RULING_SCHEMA, body, "ruling")
        if not str(body.get("said") or "").strip():
            raise Denied("say which words of the owner this ruling comes from (said): the owner sees them "
                         "when they confirm it", "invalid")
        self.sweep()
        waiting = self.db.one("SELECT COUNT(*) AS n FROM rulings WHERE key_id=? AND status='proposed'",
                              (key["id"],))["n"]
        if waiting >= PROPOSED_PER_KEY:
            raise Denied(f"{waiting} of your rulings wait for the owner's OK; wait for them before adding more",
                         "too_many")
        status = "proposed" if self.agent_needs_ok() else "active"
        ruling = self._insert(body, status=status, origin="agent", key_id=key["id"])
        name = key.get("name") or "Your agent"
        if status == "proposed":  # as the agent wrote it: a placeholder's real text is for the app, not the lock screen
            engine.notifier.push(f"{name} wants to {self._verb(ruling)}", f"You said: {ruling['said']}"[:300],
                                 url=f"{engine.public_url}/app/#/inbox", priority=3,
                                 extra={"ask": engine.push_ask("ruling", ruling["id"])})
        self._journal(ruling, f"{name} {'proposed' if status == 'proposed' else 'added'} a ruling: "
                              f"{self._label(ruling)}")
        self._tell(ruling)
        return self.view(ruling)

    def list_for(self, session: dict, key: dict, everything: bool = False) -> list[dict]:
        self.engine._guard(session, None, write=False)
        self.sweep()
        where = "" if everything else f" WHERE status IN ({','.join('?' * len(SHOWN))})"
        rows = self.db.all(f"SELECT * FROM rulings{where} ORDER BY id DESC LIMIT 500",
                           () if everything else SHOWN)
        return [self.view(self._row(r)) for r in rows]

    def agent_reopen(self, session: dict, key: dict, rid: int, why: Any) -> dict:
        """The agent raises it again (doorman rulings reopen <id> --why ...): it takes nothing from the owner."""
        self.engine._guard(session, None, write=False)
        ruling = self._get(rid)
        if ruling["status"] not in HOLDING:
            raise Denied(f"ruling {rid} is {ruling['status']}, not holding", "invalid")
        return self.view(self._reopen(ruling, _one_line(why, 300) or "the agent reopened it",
                                      by=key.get("name") or "the agent"))

    def agent_end(self, session: dict, key: dict, rid: int, why: Any) -> dict:
        """The agent ends a ruling (the owner said it's over, or it's moot): it takes nothing from the owner."""
        self.engine._guard(session, None, write=False)
        if key["role"] == "reader":
            raise Denied("reader keys don't change rulings", "role")
        return self.view(self._end(self._get(rid), _one_line(why, 300), by=key.get("name") or "the agent"))

    @staticmethod
    def view(ruling: dict) -> dict:
        out = {k: ruling[k] for k in ("id", "kind", "subject", "status", "origin", "created")}
        for k in ("note", "reopen_if", "said", "reason", "review", "decided"):
            if ruling.get(k):
                out[k] = ruling[k]
        out["match"] = {k: v for k, v in ruling["match"].items() if v}
        out["reopen"] = {k: v for k, v in ruling["reopen"].items() if v}
        return out

    # ------------------------------------------------------------------ the owner

    def owner_list(self) -> dict:
        self.sweep()
        rows = [self._row(r) for r in self.db.all(
            "SELECT r.*, k.name AS key_name FROM rulings r LEFT JOIN agent_keys k ON k.id=r.key_id "
            "ORDER BY r.id DESC LIMIT 1000")]
        return {"rulings": [self._owner_view(r) for r in rows], "agent_needs_ok": self.agent_needs_ok()}

    def inbox(self) -> list[dict]:
        """What waits for the owner: agents' rulings to confirm, rulings whose review date came."""
        self.sweep()
        rows = self.db.all("SELECT r.*, k.name AS key_name FROM rulings r LEFT JOIN agent_keys k ON k.id=r.key_id "
                           "WHERE r.status IN ('proposed','review') ORDER BY r.id")
        return [self._owner_view(self._row(r)) for r in rows]

    def owner_add(self, body: Any) -> dict:
        self.engine._validate(OWNER_SCHEMA, body, "ruling")
        ruling = self._insert(body, status="active", origin="owner", key_id=None)
        self._journal(ruling, f"Added a ruling: {self._label(ruling)}")
        self._tell(ruling)
        return self._owner_view(ruling)

    def owner_edit(self, rid: int, body: Any) -> dict:
        self.engine._validate(EDIT_SCHEMA, body, "ruling")
        ruling = self._get(rid)
        if ruling["status"] in ("ended", "declined"):
            raise Denied(f"ruling {rid} is {ruling['status']}", "invalid")
        fields = self._fields({**self._as_body(ruling), **body})
        if "review_days" in body:
            fields["review"] = self._review_date(body["review_days"])
        with self.db.tx() as conn:
            conn.execute("UPDATE rulings SET kind=?, subject=?, note=?, match=?, reopen_if=?, reopen=?, review=?, "
                         "updated=? WHERE id=?", (fields["kind"], fields["subject"], fields["note"],
                                                  fields["match"], fields["reopen_if"], fields["reopen"],
                                                  fields["review"], clock.iso(), rid))
        ruling = self._get(rid)
        self._journal(ruling, f"Changed a ruling: {self._label(ruling)}")
        self._tell(ruling)
        return self._owner_view(ruling)

    def confirm(self, rid: int) -> dict:
        ruling = self._set_from(rid, ("proposed",), "active", decided=True)
        self._journal(ruling, f"Confirmed a ruling: {self._label(ruling)}")
        self._tell(ruling)
        return self._owner_view(ruling)

    def decline(self, rid: int) -> dict:
        ruling = self._set_from(rid, ("proposed",), "declined", decided=True)
        self._journal(ruling, f"Declined a ruling: {self._label(ruling)}")
        self._tell(ruling)
        return self._owner_view(ruling)

    def keep(self, rid: int, days: Any = None) -> dict:
        """After its review date, or reopened: it holds again until a new review date."""
        days = REVIEW_DAYS if days is None else days
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650:
            raise Denied("days is 1 to 3650", "invalid")
        ruling = self._get(rid)
        if ruling["status"] not in ("active", "review", "reopened"):
            raise Denied(f"ruling {rid} is {ruling['status']}", "invalid")
        with self.db.tx() as conn:
            conn.execute("UPDATE rulings SET status='active', review=?, reason=NULL, updated=? WHERE id=?",
                         (self._review_date(days), clock.iso(), rid))
        self.engine.resolve_attention("ruling_reopened", rid)
        ruling = self._get(rid)
        self._journal(ruling, f"Kept a ruling until {ruling['review']}: {self._label(ruling)}")
        self._tell(ruling)
        return self._owner_view(ruling)

    def owner_end(self, rid: int) -> dict:
        return self._owner_view(self._end(self._get(rid), None, by="owner"))

    def agent_needs_ok(self) -> bool:
        return self.db.get_setting(NEEDS_OK, "1") != "0"

    def set_agent_needs_ok(self, value: Any) -> dict:
        if not isinstance(value, bool):
            raise Denied("agent_needs_ok is true or false", "invalid")
        self.db.set_setting(NEEDS_OK, "1" if value else "0")
        self.engine.journal.create(kind="config", tool="rulings.settings", tier="reversible", decision="run",
                                   status="done", args={"agent_needs_ok": value},
                                   summary="Agents' rulings wait for your OK" if value
                                   else "Agents' rulings hold at once")
        self.engine.feed.mark_caps_dirty()
        return {"agent_needs_ok": value}

    def _owner_view(self, ruling: dict) -> dict:
        """The owner sees placeholders turned back into their text: it's their own data."""
        out = self.view(ruling)
        restore = self.engine.pseudonyms.restore
        for k in ("subject", "note", "reopen_if", "said", "reason"):
            if out.get(k):
                out[k] = restore(out[k])
        if ruling.get("key_name"):
            out["agent"] = ruling["key_name"]
        return out

    # ------------------------------------------------------------------ housekeeping

    def sweep(self, force: bool = False) -> None:
        """At most once a minute: rulings whose review date came wait for the owner (they still hold); old
        ended ones go."""
        if not force and clock.now().timestamp() - self._swept < 60:
            return
        self._swept = clock.now().timestamp()
        today = clock.now().date().isoformat()
        due = [self._row(r) for r in self.db.all(
            "SELECT * FROM rulings WHERE status='active' AND review IS NOT NULL AND review<=?", (today,))]
        for ruling in due:
            with self.db.tx() as conn:
                conn.execute("UPDATE rulings SET status='review', updated=? WHERE id=? AND status='active'",
                             (clock.iso(), ruling["id"]))
            ruling = self._get(ruling["id"])
            self.engine.notifier.push(f"Still {ruling['kind']}?", f"{ruling['subject']}: keep the ruling or end it"[:300],
                                      url=f"{self.engine.public_url}/app/#/inbox", priority=2)
            self._tell(ruling)
        self.db.exec("DELETE FROM rulings WHERE status IN ('ended','declined') AND updated<?",
                     (clock.iso(clock.now() - timedelta(days=KEEP_ENDED_DAYS)),))

    # ------------------------------------------------------------------ inside

    def _fields(self, body: dict) -> dict:
        subject = _one_line(body["subject"], 200)
        if len(subject) < 2:
            raise Denied("the subject is empty", "invalid")
        return {
            "kind": body["kind"], "subject": subject, "note": _one_line(body.get("note"), 500) or None,
            "match": dumps({"senders": _clean_list(body.get("senders")), "refs": _clean_list(body.get("refs")),
                            "words": _clean_list(body.get("words"))}),
            "reopen_if": _one_line(body.get("reopen_if"), 500) or None,
            "reopen": dumps({"words": _clean_list(body.get("reopen_words")),
                             "attachment": bool(body.get("reopen_on_attachment"))}),
            "review": self._review_date(body.get("review_days", REVIEW_DAYS)),
        }

    @staticmethod
    def _review_date(days: Any) -> str | None:
        return None if days is None else (clock.now() + timedelta(days=int(days))).date().isoformat()

    @staticmethod
    def _as_body(ruling: dict) -> dict:
        body = {"kind": ruling["kind"], "subject": ruling["subject"], "note": ruling["note"] or "",
                "reopen_if": ruling["reopen_if"] or "", "reopen_words": ruling["reopen"].get("words") or [],
                "reopen_on_attachment": bool(ruling["reopen"].get("attachment"))}
        body.update({k: ruling["match"].get(k) or [] for k in ("senders", "refs", "words")})
        return body

    def _insert(self, body: dict, status: str, origin: str, key_id: int | None) -> dict:
        fields = self._fields(body)
        now = clock.iso()
        rid = self.db.exec(
            "INSERT INTO rulings(kind, subject, note, match, reopen_if, reopen, review, status, origin, key_id, "
            "said, created, updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (fields["kind"], fields["subject"], fields["note"], fields["match"], fields["reopen_if"],
             fields["reopen"], fields["review"], status, origin, key_id,
             _one_line(body.get("said"), 1000) or None, now, now))
        return self._get(rid)

    def _get(self, rid: Any) -> dict:
        row = self.db.one("SELECT * FROM rulings WHERE id=?", (rid,)) if isinstance(rid, int) else None
        if row is None:
            raise Denied(f"no ruling {rid}", "not_found")
        return self._row(row)

    @staticmethod
    def _row(row: dict) -> dict:
        return {**row, "match": loads(row["match"], {}) or {}, "reopen": loads(row["reopen"], {}) or {}}

    def _set_from(self, rid: int, before: tuple[str, ...], status: str, decided: bool = False) -> dict:
        ruling = self._get(rid)
        with self.db.tx() as conn:
            changed = conn.execute(
                f"UPDATE rulings SET status=?, updated=?{', decided=?' if decided else ''} WHERE id=? AND status "
                f"IN ({','.join('?' * len(before))})",
                (status, clock.iso(), *((clock.iso(),) if decided else ()), rid, *before)).rowcount
        if not changed:
            raise Denied(f"ruling {rid} is {ruling['status']}", "invalid")
        return self._get(rid)

    def _reopen(self, ruling: dict, why: str, by: str, ref: str | None = None) -> dict:
        with self.db.tx() as conn:
            conn.execute("UPDATE rulings SET status='reopened', reason=?, updated=? WHERE id=?",
                         (why, clock.iso(), ruling["id"]))
        ruling = self._get(ruling["id"])
        subject = ruling["subject"]  # pushed too: placeholders stay
        if by == "doorman":  # the agent may be the one that missed it: the owner hears it from Doorman
            self.engine.attention("ruling_reopened", ruling["id"], f"Reopened: {subject}",
                                  f"{why[0].upper()}{why[1:]}" + (f" ({ref})" if ref else "") +
                                  ". Your ruling no longer keeps it out of your agent's briefings.",
                                  url=f"{self.engine.public_url}/app/#/rulings", priority=4)
        self._journal(ruling, f"Reopened a ruling ({'by Doorman' if by == 'doorman' else by}): "
                              f"{self._label(ruling)}. {why}")
        self._tell(ruling)
        return ruling

    def _end(self, ruling: dict, why: str | None, by: str) -> dict:
        if ruling["status"] in ("ended", "declined"):
            raise Denied(f"ruling {ruling['id']} is {ruling['status']} already", "invalid")
        with self.db.tx() as conn:
            conn.execute("UPDATE rulings SET status='ended', reason=?, updated=? WHERE id=?",
                         (why or None, clock.iso(), ruling["id"]))
        self.engine.resolve_attention("ruling_reopened", ruling["id"])
        ruling = self._get(ruling["id"])
        who = "" if by == "owner" else f" ({by})"
        self._journal(ruling, f"Ended a ruling{who}: {self._label(ruling)}" + (f". {why}" if why else ""))
        self._tell(ruling)
        return ruling

    def _tell(self, ruling: dict) -> None:
        """ruling_changed to every key that may act: rulings are about the owner, not about one agent."""
        data = {"ruling_id": ruling["id"], "status": ruling["status"], "kind": ruling["kind"],
                "subject": ruling["subject"]}
        if ruling.get("reason") and ruling["status"] in ("reopened", "ended"):
            data["reason"] = ruling["reason"]
        self.engine.feed.emit("ruling_changed", self.engine.feed.keys_for_task({}), f"ruling:{ruling['id']}", **data)

    def _journal(self, ruling: dict, summary: str) -> None:
        self.engine.journal.create(kind="config", tool="rulings", tier="reversible", decision="run", status="done",
                                   args={"ruling_id": ruling["id"], "status": ruling["status"]},
                                   summary=self.engine.pseudonyms.restore(summary)[:500])

    @staticmethod
    def _verb(ruling: dict) -> str:
        return {"muted": "mute", "delegated": "mark as delegated", "done": "mark as done"}[ruling["kind"]] + \
            f": {ruling['subject']}"

    @staticmethod
    def _label(ruling: dict) -> str:
        note = f" ({ruling['note']})" if ruling.get("note") else ""
        return f"{ruling['kind']} · {ruling['subject']}{note}"

