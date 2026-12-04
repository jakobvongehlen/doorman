"""The worker's tick asks no plugin anything: polling plugins for events and checking their logins run beside
it, one job per plugin. Before, both ran inside the tick, so one mail server that stopped answering held up
approvals' expiry, leases, routines and /health (and every other plugin's poll) for up to the plugin call
timeout, every few minutes."""

import asyncio
import threading
import time

from doorman import clock
from doorman.server import start_plugin_checks, start_plugin_polls
from conftest import make_engine


def _engine(tmp_path):
    engine = make_engine(tmp_path, plugins={"notes": {"enabled": True}, "second": {"type": "notes", "enabled": True}})
    for name in ("notes", "second"):  # a trigger makes Doorman ask the plugin for events
        engine.db.exec("INSERT INTO triggers(name, plugin, event, match, task_text, enabled) VALUES"
                       "(?,?,?,?,?,1)", (f"on {name}", name, "new_thing", "{}", "Look at it"))
    return engine


def test_a_plugin_that_hangs_on_its_poll_holds_up_neither_the_tick_nor_the_other_plugins(tmp_path):
    engine = _engine(tmp_path)
    release, polled = threading.Event(), []
    engine.registry.instance("notes").poll_events = lambda cursor: release.wait(10) and ([], cursor)
    engine.registry.instance("second").poll_events = lambda cursor: polled.append(1) or ([], cursor)

    async def run():
        running = {}
        assert start_plugin_polls(engine, running) == ["notes", "second"]
        started = time.monotonic()
        for _ in range(3):
            await asyncio.to_thread(engine.tick, False)  # the server's tick, with a plugin hanging
        assert time.monotonic() - started < 5
        assert polled == [1] and "poll:notes" in running and "poll:second" not in running
        assert engine.health()[0]
        clock.advance(6 * 60)  # the next round is due: the hanging one isn't started a second time
        assert start_plugin_polls(engine, running) == ["second"]
        release.set()
        for _ in range(50):
            if not running:
                break
            await asyncio.sleep(0.05)
        assert running == {}

    asyncio.run(run())
    clock.reset()


def test_the_servers_tick_asks_no_plugin_and_a_plain_tick_still_does(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    asked = []
    notes = engine.registry.instance("notes")
    monkeypatch.setattr(type(notes), "check", lambda self: asked.append("check"))
    monkeypatch.setattr(type(notes), "poll_events", lambda self, cursor: asked.append("poll") or ([], cursor))
    engine.tick(False)
    assert asked == []
    engine.tick()  # tests and one-off callers: everything, in this thread
    assert sorted(set(asked)) == ["check", "poll"]


def test_a_plugin_that_hangs_on_its_check_holds_up_no_other_check(tmp_path):
    engine = _engine(tmp_path)
    release, checked = threading.Event(), []
    engine.registry.instance("notes").check = lambda: release.wait(10) and None
    engine.registry.instance("second").check = lambda: checked.append(1) and None

    async def run():
        running = {}
        assert start_plugin_checks(engine, running) == ["notes", "second"]
        for _ in range(50):
            if checked:
                break
            await asyncio.sleep(0.05)
        assert checked == [1] and "check:notes" in running
        assert start_plugin_checks(engine, running) == []  # not due again, and one is still running
        release.set()
        for _ in range(50):
            if not running:
                break
            await asyncio.sleep(0.05)
        assert running == {}

    asyncio.run(run())


def test_events_a_background_poll_brings_reach_the_feed_and_the_triggers(tmp_path):
    engine = _engine(tmp_path)
    engine.registry.instance("notes").poll_events = lambda cursor: (
        [{"type": "new_thing", "id": "n1", "ref": "notes:n1"}], "c1")
    engine.registry.instance("second").poll_events = lambda cursor: ([], cursor)

    async def run():
        running = {}
        start_plugin_polls(engine, running)
        for _ in range(50):
            if not running:
                break
            await asyncio.sleep(0.05)

    asyncio.run(run())
    assert engine.registry.cursor("notes") == "c1"
    assert [t["text"] for t in engine.tasks.list(limit=10)] == ["Look at it"]
