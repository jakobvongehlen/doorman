"""A revert is claimed before the plugin is asked to undo, and a failed undo is written down.

Two reverts of one entry at once (a double tap, or `doorman undo` beside the owner's Revert) both passed the
"has it changed since" check and both undid: for a delete that could make the object twice. And an undo that
raised left nothing in the journal, while the later changes it had already reverted stayed reverted."""

import threading

from doorman.plugin_api import PluginError


def _note(agent, body="Thu 08:00"):
    return agent.call("notes.create", {"title": "Gym", "body": body})["result"]["id"]


def _tool_class(engine, entry_id):
    return type(engine._tool_object(engine.journal.get(entry_id)))


def test_a_second_revert_of_the_same_entry_while_the_first_runs_undoes_nothing(engine, agent, monkeypatch):
    note_id = _note(agent)
    entry_id = agent.call("notes.update", {"id": note_id, "body": "Fri 08:00"})["entry_id"]
    cls = _tool_class(engine, entry_id)
    undo, started, go, calls = cls.undo, threading.Event(), threading.Event(), []

    def slow_undo(self, object_ref, before, after):
        calls.append(object_ref)
        started.set()
        assert go.wait(5)
        return undo(self, object_ref, before, after)

    monkeypatch.setattr(cls, "undo", slow_undo)
    first = {}
    thread = threading.Thread(target=lambda: first.update(engine.revert_entry(entry_id)))
    thread.start()
    assert started.wait(5)  # the first revert is inside the plugin's undo
    second = engine.revert_entry(entry_id)
    assert second["reverted"] == [] and second["skipped"] == [
        {"entry_id": entry_id, "reason": "is being reverted right now"}]
    go.set()
    thread.join(5)
    assert first["reverted"] == [entry_id] and calls == [note_id]
    reverts = engine.db.all("SELECT id FROM journal WHERE kind='revert' AND reverts=?", (entry_id,))
    assert len(reverts) == 1
    assert engine.registry.instance("notes").load(note_id)["body"] == "Thu 08:00"


def test_an_undo_that_fails_is_in_the_journal_and_can_be_tried_again(engine, agent, monkeypatch):
    note_id = _note(agent)
    entry_id = agent.call("notes.update", {"id": note_id, "body": "Fri 08:00"})["entry_id"]
    cls = _tool_class(engine, entry_id)

    def broken(self, object_ref, before, after):
        raise PluginError("the notes server didn't answer")

    monkeypatch.setattr(cls, "undo", broken)
    out = engine.revert_entry(entry_id)
    assert out["reverted"] == [] and len(out["failed"]) == 1
    failed = out["failed"][0]
    assert failed["entry_id"] == entry_id and "didn't answer" in failed["reason"]
    revert = engine.journal.get(failed["revert_id"])
    assert revert["kind"] == "revert" and revert["status"] == "failed" and "didn't answer" in revert["error"]
    assert engine.journal.get(entry_id)["status"] == "done"  # still to be reverted

    monkeypatch.undo()  # the server is back
    assert engine.revert_entry(entry_id)["reverted"] == [entry_id]
    assert engine.registry.instance("notes").load(note_id)["body"] == "Thu 08:00"


def test_a_failed_undo_still_says_which_later_changes_it_had_reverted(engine, agent, monkeypatch):
    note_id = _note(agent)
    first = agent.call("notes.update", {"id": note_id, "body": "Fri 08:00"})["entry_id"]
    second = agent.call("notes.update", {"id": note_id, "body": "Sat 08:00"})["entry_id"]
    cls = _tool_class(engine, first)
    undo, seen = cls.undo, []

    def second_time_broken(self, object_ref, before, after):
        seen.append(after["body"])
        if len(seen) == 2:  # the later change is undone first; then the entry itself fails
            raise PluginError("the notes server didn't answer")
        return undo(self, object_ref, before, after)

    monkeypatch.setattr(cls, "undo", second_time_broken)
    out = engine.revert_entry(first)
    assert out["reverted"] == [second]
    assert [f["entry_id"] for f in out["failed"]] == [first]
    assert engine.registry.instance("notes").load(note_id)["body"] == "Fri 08:00"


def test_a_plugin_that_cant_say_what_is_there_now_fails_the_revert_without_undoing(engine, agent, monkeypatch):
    note_id = _note(agent)
    entry_id = agent.call("notes.update", {"id": note_id, "body": "Fri 08:00"})["entry_id"]
    cls = _tool_class(engine, entry_id)

    def broken(self, object_ref):
        raise PluginError("the notes server didn't answer")

    monkeypatch.setattr(cls, "current", broken)
    out = engine.revert_entry(entry_id)
    assert out["reverted"] == [] and [f["entry_id"] for f in out["failed"]] == [entry_id]
    monkeypatch.undo()
    assert engine.registry.instance("notes").load(note_id)["body"] == "Fri 08:00"
    assert engine.revert_entry(entry_id)["reverted"] == [entry_id]
