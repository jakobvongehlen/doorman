"""A changeset always ends: a plugin that fails during Apply fails its own action and the rest go on, a
selection that names no action is refused before anything runs, and one a crash cut off is closed at the
next start with what the journal says of it. Before, any of the three left it in `applying` for good: gone
from the inbox, neither applied nor rejected, and the agent's `doorman wait changeset:N` never ended."""

import pytest

from doorman.plugin_api import Denied, PluginError
from conftest import Agent, make_engine


def note(agent, title="Gym", body="Thu 08:00"):
    return agent.call("notes.create", {"title": title, "body": body})["result"]["id"]


def _two_updates(engine, agent):
    gym, dentist = note(agent), note(agent, "Dentist", "Thu 11:00")
    cs = engine.propose_changeset(agent.session, agent.key, "Keep Thursday morning free", [
        {"tool": "notes.update", "args": {"id": gym, "body": "Fri 08:00"}},
        {"tool": "notes.update", "args": {"id": dentist, "body": "Thu 15:00"}},
    ])
    return cs, gym, dentist


def test_a_plugin_that_fails_during_apply_fails_its_action_and_the_rest_go_on(engine, agent, monkeypatch):
    cs, gym, dentist = _two_updates(engine, agent)
    plugin = engine.registry.instance("notes")
    load = plugin.load

    def flaky(note_id):
        if note_id == gym:
            raise PluginError("the notes server didn't answer")
        return load(note_id)

    monkeypatch.setattr(plugin, "load", flaky)
    result = engine.apply_changeset(cs["id"])
    assert [r["status"] for r in result["results"]] == ["failed", "done"]
    assert "didn't answer" in result["results"][0]["error"]
    assert result["status"] == "partially_applied"
    stored = engine.changeset(cs["id"])
    assert stored["status"] == "partially_applied" and len(stored["result"]["results"]) == 2
    monkeypatch.undo()
    assert plugin.load(dentist)["body"] == "Thu 15:00" and plugin.load(gym)["body"] == "Thu 08:00"


@pytest.mark.parametrize("selected", [[7], [-1], [0, 0], "0", [True], [0.5]])
def test_a_selection_that_names_no_action_is_refused_and_the_changeset_stays_open(engine, agent, selected):
    cs, gym, _ = _two_updates(engine, agent)
    with pytest.raises(Denied) as refused:
        engine.apply_changeset(cs["id"], selected)
    assert refused.value.code == "invalid"
    assert engine.changeset(cs["id"])["status"] == "proposed"
    assert engine.apply_changeset(cs["id"], [0])["status"] == "partially_applied"  # still there to apply
    assert engine.registry.instance("notes").load(gym)["body"] == "Fri 08:00"


def test_a_changeset_a_crash_cut_off_is_closed_at_the_next_start(tmp_path):
    engine = make_engine(tmp_path)
    agent = Agent(engine)
    gym = note(agent)
    cs = engine.propose_changeset(agent.session, agent.key, "Tell the team", [
        {"tool": "notes.update", "args": {"id": gym, "body": "Fri 08:00"}},
        {"tool": "notes.send_copy", "args": {"id": gym, "to": "team@elsewhere.example"}},
        {"tool": "notes.create", "args": {"title": "Never reached"}},
    ])
    # Doorman dies in the middle of Apply: the changeset is claimed, the first two actions are in the
    # journal (one done, the send waiting to be put on an approval), the third never started
    engine.db.exec("UPDATE changesets SET status='applying' WHERE id=?", (cs["id"],))
    for action in cs["actions"][:2]:
        engine.call_tool(agent.session, agent.key, action["tool"], action["args"], changeset_id=cs["id"],
                         defer_approval=True)

    again = make_engine(tmp_path)  # the restart
    assert again.recover_interrupted()["changesets"] == [cs["id"]]
    stored = again.changeset(cs["id"])
    assert stored["status"] == "partially_applied"
    assert [r["status"] for r in stored["result"]["results"]] == ["done", "waiting_approval", "failed"]
    assert "stopped" in stored["result"]["results"][2]["error"]
    # the send that waited for an approval that was never made has one now, so the owner can decide it
    approval = again.approvals.get(stored["result"]["approval_id"])
    assert approval["status"] == "pending" and approval["changeset_id"] == cs["id"]
    assert approval["journal_ids"] == [stored["result"]["results"][1]["entry_id"]]
    assert again.recover_interrupted()["changesets"] == []  # once


def test_wait_ends_for_a_changeset_closed_after_a_crash(tmp_path):
    from fastapi.testclient import TestClient

    from doorman.api.agent import create_agent_app

    engine = make_engine(tmp_path)
    agent = Agent(engine)
    cs = engine.propose_changeset(agent.session, agent.key, "Notes", [
        {"tool": "notes.create", "args": {"title": "One"}}])
    engine.db.exec("UPDATE changesets SET status='applying' WHERE id=?", (cs["id"],))
    client = TestClient(create_agent_app(engine), headers={"Authorization": f"Bearer {agent.token}"})
    waiting = client.get("/v1/wait", params={"for": f"changeset:{cs['id']}", "wait": 0}).json()
    assert waiting["done"] is False and waiting["outcome"] == "applying"
    engine.recover_interrupted()
    ended = client.get("/v1/wait", params={"for": f"changeset:{cs['id']}", "wait": 0}).json()
    assert ended["done"] is True and ended["outcome"] == "partly"
