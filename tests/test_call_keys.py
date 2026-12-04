"""A call that carries a key runs once, however often it is sent.

An agent whose connection dropped, or whose client gave up after two minutes while a slow plugin was still
working, couldn't tell whether its call had run. Sending it again made the note, the calendar entry or the
approval a second time. With an `Idempotency-Key` header the repeat gets the first call's answer instead."""

import importlib.util
import io
import json
import threading
import urllib.error
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from doorman.api.agent import create_agent_app
from conftest import Agent, make_engine

CLI = Path(__file__).resolve().parent.parent / "doorman/agent_skill/scripts/doorman.py"
GYM = {"args": {"title": "Gym", "body": "Thu 08:00"}}


@pytest.fixture
def world(tmp_path):
    engine = make_engine(tmp_path)
    agent = Agent(engine)
    return engine, agent, TestClient(create_agent_app(engine), headers={"Authorization": f"Bearer {agent.token}"})


def _notes(engine) -> int:
    return engine.db.one("SELECT COUNT(*) AS n FROM journal WHERE tool='notes.create'")["n"]


def test_a_call_sent_again_with_its_key_gets_the_first_answer_and_runs_once(world):
    engine, agent, api = world
    first = api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"}).json()
    again = api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"}).json()
    assert first["status"] == "done" and "repeat" not in first
    assert again == {**first, "repeat": True}
    assert _notes(engine) == 1
    api.post("/v1/tools/notes.create", json=GYM)  # without a key every call is its own, as before
    api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k2"})
    assert _notes(engine) == 3


def test_a_send_sent_again_makes_no_second_approval(world):
    engine, agent, api = world
    note_id = agent.call("notes.create", GYM["args"])["result"]["id"]
    send = {"args": {"id": note_id, "to": "anna@example.org"}}
    first = api.post("/v1/tools/notes.send_copy", json=send, headers={"Idempotency-Key": "s1"}).json()
    again = api.post("/v1/tools/notes.send_copy", json=send, headers={"Idempotency-Key": "s1"}).json()
    assert first["status"] == "waiting_approval" and again["approval_id"] == first["approval_id"]
    assert len(engine.approvals.pending()) == 1


def test_a_key_stands_for_one_call_so_other_arguments_under_it_are_refused(world):
    engine, agent, api = world
    api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"})
    other = api.post("/v1/tools/notes.create", json={"args": {"title": "Dentist"}}, headers={"Idempotency-Key": "k1"})
    assert other.status_code == 403 and other.json()["code"] == "invalid"
    assert "another call" in other.json()["reason"] and _notes(engine) == 1


def test_a_repeat_while_the_first_still_runs_is_told_to_ask_again_shortly(world, monkeypatch):
    engine, agent, api = world
    create = type(engine.registry.find_tool("notes.create")[2])
    execute, started, go = create.execute, threading.Event(), threading.Event()

    def slow(self, args, before):
        started.set()
        assert go.wait(10)
        return execute(self, args, before)

    monkeypatch.setattr(create, "execute", slow)
    first = {}
    thread = threading.Thread(target=lambda: first.update(
        api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"}).json()))
    thread.start()
    assert started.wait(10)
    during = api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"})
    assert during.status_code == 429 and during.json()["code"] == "busy" and during.json()["retry_after"] <= 10
    go.set()
    thread.join(10)
    after = api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"}).json()
    assert after == {**first, "repeat": True} and _notes(engine) == 1


def test_a_refused_call_uses_up_nothing_the_corrected_one_runs_under_the_same_key(world):
    engine, agent, api = world
    engine.plugin_setup.switch("notes", enabled=False)
    refused = api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"})
    assert refused.status_code == 403
    engine.plugin_setup.switch("notes", enabled=True)
    done = api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"}).json()
    assert done["status"] == "done" and "repeat" not in done


def test_a_call_a_restart_cut_off_is_not_run_again_under_its_key(tmp_path):
    engine = make_engine(tmp_path)
    agent = Agent(engine)
    assert engine.call_keys.begin(agent.key["id"], "k1", "notes.create", GYM) is None  # running when Doorman died
    again = make_engine(tmp_path)
    again.recover_interrupted()
    api = TestClient(create_agent_app(again), headers={"Authorization": f"Bearer {agent.token}"})
    answer = api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"})
    assert answer.status_code == 403 and answer.json()["code"] == "interrupted"
    assert "journal" in answer.json()["reason"] and _notes(again) == 0
    fresh = api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k2"}).json()
    assert fresh["status"] == "done"  # the agent looked, and decided to call again


def test_two_agents_may_use_the_same_key_text(world):
    engine, agent, api = world
    other = Agent(engine, role="solo")
    theirs = TestClient(create_agent_app(engine), headers={"Authorization": f"Bearer {other.token}"})
    api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"})
    out = theirs.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"}).json()
    assert "repeat" not in out and _notes(engine) == 2


def test_keys_are_forgotten_after_a_day(world):
    from doorman import clock

    engine, agent, api = world
    api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k1"})
    clock.advance(25 * 3600)
    try:
        api.post("/v1/tools/notes.create", json=GYM, headers={"Idempotency-Key": "k2"})
        assert [r["request_key"] for r in engine.db.all("SELECT request_key FROM call_keys")] == ["k2"]
    finally:
        clock.reset()


# --- the command -----------------------------------------------------------------------------------------

def _cli():
    spec = importlib.util.spec_from_file_location("doorman_cli", CLI)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    return cli


class _Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _wire(cli, api, monkeypatch, lose=0, refuse=False):
    """The command's HTTP goes to the app. `lose`: that many answers get lost on the way back (the call
    itself arrives and runs); `refuse`: nothing listens at all. Returns the requests that were sent."""
    sent = []

    def urlopen(request, timeout=None):
        if refuse:
            raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
        sent.append(request)
        path = request.full_url.split("http://doorman", 1)[1]
        answer = api.request(request.get_method(), path, content=request.data, headers=dict(request.header_items()))
        if len(sent) <= lose:
            raise TimeoutError("timed out")
        if answer.status_code >= 400:
            raise urllib.error.HTTPError(request.full_url, answer.status_code, "", {}, io.BytesIO(answer.content))
        return _Answer(answer.content)

    monkeypatch.setattr(cli.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)
    return sent


@pytest.fixture
def command(world, tmp_path, monkeypatch):
    engine, agent, api = world
    monkeypatch.setenv("DOORMAN_URL", "http://doorman")
    monkeypatch.setenv("DOORMAN_TOKEN", agent.token)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("DOORMAN_SESSION", raising=False)
    return engine, api, _cli()


def test_the_command_asks_again_with_the_same_key_when_the_answer_got_lost(command, monkeypatch, capsys):
    engine, api, cli = command
    sent = _wire(cli, api, monkeypatch, lose=1)
    cli.main(["call", "notes.create", "title=Gym", "--out", "json"])
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "done" and out["repeat"] is True
    keys = [r.get_header("Idempotency-key") for r in sent]
    assert len(keys) == 2 and keys[0] and keys[0] == keys[1]
    assert _notes(engine) == 1


def test_every_run_of_the_command_is_its_own_call(command, monkeypatch, capsys):
    engine, api, cli = command
    sent = _wire(cli, api, monkeypatch)
    cli.main(["call", "notes.create", "title=Gym"])
    cli.main(["call", "notes.create", "title=Gym"])
    assert _notes(engine) == 2 and sent[0].get_header("Idempotency-key") != sent[1].get_header("Idempotency-key")
    cli.main(["call", "notes.create", "title=Gym", "--key", "mine"])
    cli.main(["call", "notes.create", "title=Gym", "--key", "mine"])  # the agent's own key: one call
    assert _notes(engine) == 3


def test_the_command_that_gives_up_says_the_call_may_have_run_and_how_to_ask_again(command, monkeypatch, capsys):
    engine, api, cli = command
    _wire(cli, api, monkeypatch, lose=10**6)
    ticks = iter(range(0, 10**6, 60))
    monkeypatch.setattr(cli, "now", lambda: next(ticks))
    with pytest.raises(SystemExit) as stopped:
        cli.main(["call", "notes.create", "title=Gym", "--key", "mine"])
    message = str(stopped.value)
    assert "may have run" in message and "--key mine" in message and "unreachable" not in message
    assert _notes(engine) == 1  # it did run, once, however often the command asked


def test_nothing_listening_is_still_unreachable(command, monkeypatch):
    engine, api, cli = command
    _wire(cli, api, monkeypatch, refuse=True)
    with pytest.raises(SystemExit) as stopped:
        cli.main(["call", "notes.create", "title=Gym"])
    assert "unreachable" in str(stopped.value) and "may have run" not in str(stopped.value)


# --- over MCP ----------------------------------------------------------------------------------------------

def test_the_mcp_call_tool_takes_a_key(world):
    engine, agent, api = world

    def call(**arguments):
        out = api.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": "call", "arguments": arguments}}).json()["result"]
        return json.loads(out["content"][0]["text"])

    first = call(name="notes.create", args=GYM["args"], key="m1")
    again = call(name="notes.create", args=GYM["args"], key="m1")
    assert first["status"] == "done" and again["repeat"] is True and _notes(engine) == 1
    tools = api.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()["result"]["tools"]
    spec = next(t for t in tools if t["name"] == "call")
    assert "key" in spec["inputSchema"]["properties"] and "again" in spec["description"]
