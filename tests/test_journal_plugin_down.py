"""The journal and "revert this task" stay readable while a plugin can't run.

A plugin in its own process answers "can this be undone?" from that process. When it can't start (a bad
setting, a missing package after an upgrade), that question raised, and the whole journal page answered 502
as soon as one of that plugin's entries was on it: just when the owner needs the journal."""

from fastapi.testclient import TestClient

from doorman.api.owner import create_owner_app
from doorman.plugin_api import PluginError
from conftest import Agent, make_engine


def _down(engine, monkeypatch, tool="notes.update"):
    """The notes plugin's process doesn't start any more: every question to its tools raises. Returns the
    list of questions that were asked."""
    plugin, short = tool.split(".")
    _, obj = engine.registry.tool_for_revert(plugin, short)
    asked = []

    def gone(*args, **kwargs):
        asked.append(1)
        raise PluginError("notes didn't start: No module named 'missing'")

    for cls in {type(obj), *[type(engine.registry.tool_for_revert(plugin, t)[1])
                             for t in ("create", "delete", "send_copy")]}:
        for method in ("can_undo", "follow_up", "render_diff", "outgoing"):
            monkeypatch.setattr(cls, method, gone)
    return asked


def _world(tmp_path):
    engine = make_engine(tmp_path, dev_owner_token="dev")
    agent = Agent(engine)
    note_id = agent.call("notes.create", {"title": "Gym", "body": "Thu 08:00"})["result"]["id"]
    for day in ("Fri", "Sat", "Sun"):
        agent.call("notes.update", {"id": note_id, "body": f"{day} 08:00"})
    owner = TestClient(create_owner_app(engine), headers={"Authorization": "Bearer dev", "X-Requested-With": "t"})
    return engine, agent, note_id, owner


def test_the_journal_lists_a_broken_plugins_entries_and_says_they_cant_be_reverted_now(tmp_path, monkeypatch):
    engine, agent, note_id, owner = _world(tmp_path)
    _down(engine, monkeypatch)
    answer = owner.get("/owner/journal")
    assert answer.status_code == 200
    entries = answer.json()["entries"]
    assert len(entries) == 4
    for entry in entries:
        assert entry["revertable"] is False
        assert "didn't start" in entry["plugin_problem"]
        assert entry["diff"]  # the generic one, from what the journal kept


def test_a_plugin_that_cant_start_is_asked_once_per_page_not_once_per_entry(tmp_path, monkeypatch):
    engine, agent, note_id, owner = _world(tmp_path)
    asked = _down(engine, monkeypatch)
    assert owner.get("/owner/journal").status_code == 200
    assert len(asked) == 1


def test_revert_this_task_skips_what_a_broken_plugin_did_and_says_why(tmp_path, monkeypatch):
    engine, agent, note_id, owner = _world(tmp_path)
    _down(engine, monkeypatch)
    plan = engine.revert_scope(since="2000-01-01T00:00:00+00:00", preview=True)
    assert plan["will_revert"] == []
    assert len(plan["skipped"]) == 4
    assert all("didn't start" in item["reason"] for item in plan["skipped"])


def test_a_plugin_that_works_again_is_asked_again(tmp_path, monkeypatch):
    engine, agent, note_id, owner = _world(tmp_path)
    _down(engine, monkeypatch)
    assert owner.get("/owner/journal").json()["entries"][0]["revertable"] is False
    monkeypatch.undo()
    newest = owner.get("/owner/journal").json()["entries"][0]
    assert newest["revertable"] is True and "plugin_problem" not in newest


def test_the_journal_page_has_a_size_limit(tmp_path):
    engine, agent, note_id, owner = _world(tmp_path)
    assert owner.get("/owner/journal", params={"limit": 100000}).status_code == 200
    assert len(owner.get("/owner/journal", params={"limit": 2}).json()["entries"]) == 2
    asked = []
    listing = engine.journal.list
    engine.journal.list = lambda **kw: asked.append(kw["limit"]) or listing(**kw)
    owner.get("/owner/journal", params={"limit": 100000})
    assert asked == [500]
