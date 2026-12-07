"""Rulings: the owner's word on items an agent would raise again, what reopens them, and who may make them."""

from datetime import timedelta
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from doorman import clock
from doorman.api.agent import create_agent_app
from doorman.api.owner import create_owner_app
from doorman.plugin_api import Denied
from conftest import FAKE_PLUGINS, Agent, make_engine
from soft_authenticator import SoftAuthenticator
from test_api import register
from test_events import load_cli, poll

CSRF = {"X-Requested-With": "doorman"}
OWNER_URL = "http://localhost:8711"
DUNNING = {"kind": "muted", "subject": "Stadtwerke reminder INV-2041", "said": "that bill is wrong",
           "senders": ["stadtwerke"], "words": ["INV-2041"], "reopen_if": "a debt collector, a court order",
           "reopen_words": ["Inkasso"], "reopen_on_attachment": True}


@pytest.fixture
def world(tmp_path):
    engine = make_engine(tmp_path, public_url=OWNER_URL, plugin_paths=[FAKE_PLUGINS], plugins={
        "mail": {"type": "fake_mail", "enabled": True}, "notes": {"enabled": True}})
    mailbox = engine.registry.instance("mail")
    engine.poll_triggers()  # the first poll only notes where "now" is
    yield engine, mailbox
    clock.reset()


def events_of(engine, key, type_="ruling_changed"):
    feed = engine.event_feed(engine.auth.session_for(key, None), key, limit=200)
    return [e for e in feed["doorman"] if e["type"] == type_]


def pushes(engine, start):
    return [r["title"] for r in engine.db.all("SELECT title FROM notifications ORDER BY id") if r["title"].startswith(start)]


def test_an_agents_ruling_waits_for_the_owners_ok(world):
    engine, _ = world
    agent = Agent(engine)
    ruling = engine.rulings.add(agent.session, agent.key, dict(DUNNING))
    assert ruling["status"] == "proposed" and ruling["origin"] == "agent" and ruling["said"] == "that bill is wrong"
    assert ruling["match"] == {"senders": ["stadtwerke"], "words": ["INV-2041"]}
    assert ruling["reopen"] == {"words": ["Inkasso"], "attachment": True}
    assert pushes(engine, "test-solo wants to mute") == ["test-solo wants to mute: Stadtwerke reminder INV-2041"]
    [waiting] = engine.rulings.inbox()
    assert waiting["id"] == ruling["id"] and waiting["agent"] == "test-solo"
    # a proposed ruling holds nothing yet
    assert engine.rulings.mark([{"ref": "mail:x", "from": ["Stadtwerke <i@inv.example>"],
                                 "subject": "Reminder INV-2041"}])[0].get("ruling") is None

    engine.rulings.confirm(ruling["id"])
    assert engine.rulings.inbox() == []
    assert [e["status"] for e in events_of(engine, agent.key)] == ["proposed", "active"]
    journal = [e["summary"] for e in engine.journal.list(limit=10) if e["tool"] == "rulings"]
    assert journal[0].startswith("Confirmed a ruling: muted · Stadtwerke")
    assert journal[1].startswith("test-solo proposed a ruling")
    with pytest.raises(Denied):
        engine.rulings.confirm(ruling["id"])  # once


def test_an_agents_ruling_needs_the_owners_words_and_a_reader_makes_none(world):
    engine, _ = world
    agent = Agent(engine)
    with pytest.raises(Denied, match="said"):
        engine.rulings.add(agent.session, agent.key, {**DUNNING, "said": " "})
    reader = Agent(engine, role="reader")
    with pytest.raises(Denied):
        engine.rulings.add(reader.session, reader.key, dict(DUNNING))
    with pytest.raises(Denied):
        engine.rulings.add(agent.session, agent.key, {**DUNNING, "kind": "ignored"})


def test_with_the_owners_leave_an_agents_ruling_holds_at_once(world):
    engine, _ = world
    engine.rulings.set_agent_needs_ok(False)
    agent = Agent(engine)
    assert engine.rulings.add(agent.session, agent.key, dict(DUNNING))["status"] == "active"
    assert pushes(engine, "test-solo wants") == []  # nothing to confirm, so no push
    assert engine.rulings.inbox() == []


def test_matching_items_carry_the_ruling_in_reads_and_events(world):
    engine, mailbox = world
    ruling = engine.rulings.owner_add(dict(DUNNING))
    agent = Agent(engine)
    mailbox.add("inbox", "Stadtwerke Billing <billing@stadtwerke.example>", "Reminder INV-2041", "Please pay")
    mailbox.add("inbox", "Stadtwerke Billing <billing@stadtwerke.example>", "Another file INV-99", "...")
    mailbox.add("inbox", "anna@example.com", "INV-2041?", "what's this")  # the words, not the sender
    poll(engine)
    rows = agent.read("mail.search", {"folder": "inbox"})
    marked = {r["subject"]: r.get("ruling") for r in rows}
    assert marked["Reminder INV-2041"] == {"id": ruling["id"], "kind": "muted", "status": "active",
                                              "subject": "Stadtwerke reminder INV-2041",
                                              "reopen_if": "a debt collector, a court order"}
    assert marked["Another file INV-99"] is None and marked["INV-2041?"] is None
    feed = engine.event_feed(agent.session, agent.key, limit=50)["events"]
    assert [e.get("ruling", {}).get("id") for e in feed] == [ruling["id"], None, None]
    # one message read on its own says so too
    assert agent.read("mail.read", {"id": "m1"})["ruling"]["id"] == ruling["id"]


def test_doorman_reopens_a_ruling_on_its_words_or_an_attachment_and_tells_everyone(world):
    engine, mailbox = world
    ruling = engine.rulings.owner_add(dict(DUNNING))
    agent = Agent(engine)
    mailbox.add("inbox", "anna@example.com", "Inkasso INV-2041", "not the sender")  # no match: nothing
    mailbox.add("inbox", "Stadtwerke Billing <billing@stadtwerke.example>", "Reminder INV-2041", "Please pay")
    poll(engine)
    assert engine.rulings._get(ruling["id"])["status"] == "active"
    # the word in the body, not the subject: Doorman reads the item itself
    mailbox.add("inbox", "Stadtwerke Billing <billing@stadtwerke.example>", "Final reminder INV-2041",
                "We are passing this to Inkasso.")
    poll(engine)
    reopened = engine.rulings._get(ruling["id"])
    assert reopened["status"] == "reopened" and reopened["reason"] == "a new item mentions “Inkasso”"
    [item] = [a for a in engine.attention_list() if a["kind"] == "ruling_reopened"]
    assert item["title"] == "Reopened: Stadtwerke reminder INV-2041" and "(mail:m3)" in item["detail"]
    assert [e["status"] for e in events_of(engine, agent.key)] == ["reopened"]  # the key came after it was added
    # a reopened ruling holds nothing, and says why to the agent
    assert agent.read("mail.read", {"id": "m3"})["ruling"]["status"] == "reopened"

    engine.rulings.keep(ruling["id"], 30)  # the owner: a false alarm
    assert engine.rulings._get(ruling["id"])["status"] == "active"
    assert not [a for a in engine.attention_list() if a["kind"] == "ruling_reopened"]
    mid = mailbox.add("inbox", "Stadtwerke Billing <billing@stadtwerke.example>", "File INV-2041", "see attachment")
    mailbox.attach(mid, "letter.pdf", "application/pdf", "...")
    poll(engine)
    assert engine.rulings._get(ruling["id"])["reason"] == "a new item has an attachment"


def test_a_ruling_comes_up_for_review_and_holds_until_the_owner_decides(world):
    engine, _ = world
    ruling = engine.rulings.owner_add({"kind": "delegated", "subject": "Project kickoff scheduling", "note": "Anna",
                                       "words": ["kickoff"], "reopen_if": "a mail asks me directly"})
    assert ruling["review"] == (clock.now() + timedelta(days=30)).date().isoformat()
    clock.advance(31 * 86400)
    engine.rulings.sweep(force=True)
    assert engine.rulings._get(ruling["id"])["status"] == "review"
    assert pushes(engine, "Still delegated?") == ["Still delegated?"]
    assert [r["id"] for r in engine.rulings.inbox()] == [ruling["id"]]
    assert engine.rulings.mark({"ref": "mail:1", "subject": "Kickoff meeting"})["ruling"]["status"] == "review"
    kept = engine.rulings.keep(ruling["id"], 14)
    assert kept["status"] == "active" and engine.rulings.inbox() == []
    engine.rulings.owner_end(ruling["id"])
    assert "ruling" not in engine.rulings.mark({"ref": "mail:1", "subject": "Kickoff meeting"})


def test_agents_may_end_or_reopen_a_ruling_but_not_keep_it(world):
    engine, _ = world
    agent = Agent(engine)
    ruling = engine.rulings.owner_add({"kind": "done", "subject": "Rental deposit dispute", "words": ["deposit"]})
    out = engine.rulings.agent_reopen(agent.session, agent.key, ruling["id"], "a new court deadline")
    assert out["status"] == "reopened" and out["reason"] == "a new court deadline"
    assert not [a for a in engine.attention_list() if a["kind"] == "ruling_reopened"]  # the agent raises it itself
    with pytest.raises(Denied):
        engine.rulings.agent_reopen(agent.session, agent.key, ruling["id"], "again")
    assert engine.rulings.agent_end(agent.session, agent.key, ruling["id"], "settled for good")["status"] == "ended"
    assert engine.rulings.list_for(agent.session, agent.key) == []
    assert [r["status"] for r in engine.rulings.list_for(agent.session, agent.key, everything=True)] == ["ended"]


def test_the_owner_and_agent_apis(world):
    engine, _ = world
    owner = TestClient(create_owner_app(engine), base_url=OWNER_URL)
    register(engine, owner, SoftAuthenticator("localhost", OWNER_URL))
    token = engine.auth.create_key("claude", "solo")
    agent = TestClient(create_agent_app(engine), headers={"Authorization": f"Bearer {token}"})
    added = agent.post("/v1/rulings", json=dict(DUNNING)).json()["ruling"]
    assert added["status"] == "proposed"
    listed = agent.get("/v1/rulings").json()
    assert [r["id"] for r in listed["rulings"]] == [added["id"]] and listed["needs_ok"] is True
    assert agent.get("/v1/capabilities").json()["rulings"] == {"enabled": True, "needs_ok": True}

    inbox = owner.get("/owner/inbox").json()
    assert [r["id"] for r in inbox["rulings"]] == [added["id"]] and inbox["rulings"][0]["agent"] == "claude"
    assert owner.post(f"/owner/rulings/{added['id']}/confirm", headers=CSRF).json()["status"] == "active"
    assert owner.get("/owner/inbox").json()["rulings"] == []
    edited = owner.post(f"/owner/rulings/{added['id']}", headers=CSRF, json={"note": "Tom checked it"}).json()
    assert edited["note"] == "Tom checked it" and edited["match"]["words"] == ["INV-2041"]
    mine = owner.post("/owner/rulings", headers=CSRF, json={"kind": "done", "subject": "Rental deposit dispute",
                                                            "review_days": None}).json()
    assert mine["origin"] == "owner" and mine["status"] == "active" and "review" not in mine
    assert owner.post(f"/owner/rulings/{mine['id']}/end", headers=CSRF).json()["status"] == "ended"
    assert owner.post(f"/owner/rulings/{mine['id']}/nope", headers=CSRF).json()["code"] == "not_found"
    data = owner.get("/owner/rulings").json()
    assert [r["status"] for r in data["rulings"]] == ["ended", "active"] and data["agent_needs_ok"] is True
    # letting agents' rulings hold at once takes a fresh check
    clock.advance(6 * 60)
    stale = owner.post("/owner/rulings/settings", headers=CSRF, json={"agent_needs_ok": False})
    assert stale.status_code == 403 and stale.json()["code"] == "reauth" and engine.rulings.agent_needs_ok()

    assert agent.post(f"/v1/rulings/{added['id']}/end", json={"why": "moot"}).json()["ruling"]["status"] == "ended"
    assert agent.post("/v1/rulings/999/end", json={}).json()["code"] == "not_found"


def test_the_cli_adds_and_lists_rulings(world, tmp_path, monkeypatch, capsys):
    engine, _ = world
    token = engine.auth.create_key("claude", "solo")
    api = TestClient(create_agent_app(engine), headers={"Authorization": f"Bearer {token}"})
    cli = load_cli()
    monkeypatch.setenv("DOORMAN_TOKEN", token)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    def through_app(method, path, body=None, query=None, **kw):
        if method == "GET":
            return api.get(f"{path}?{urlencode({k: v for k, v in (query or {}).items() if v is not None})}").json()
        return api.post(path, json=body).json()

    monkeypatch.setattr(cli, "api", through_app)
    cli.main(["rulings", "add", "Stadtwerke reminder INV-2041", "--kind", "muted", "--said", "wrong",
              "--sender", "stadtwerke", "--word", "INV-2041", "--reopen-if", "a debt collector",
              "--reopen-word", "Inkasso", "--reopen-on-attachment"])
    out = capsys.readouterr().out
    assert '"status": "proposed"' in out and "waits for the owner's OK" in out
    cli.main(["rulings"])
    line = capsys.readouterr().out.strip()
    assert line.startswith("#1 proposed  ·  muted  ·  Stadtwerke reminder INV-2041")
    assert "match senders stadtwerke; words INV-2041" in line
    assert "Doorman reopens on: Inkasso, an attachment" in line
    assert cli.flags({"ruling": {"id": 1, "kind": "muted", "status": "active"}}) == "ruling#1 muted"
    assert cli.flags({"ruling": {"id": 1, "kind": "muted", "status": "reopened"}}) == "ruling#1 REOPENED"
