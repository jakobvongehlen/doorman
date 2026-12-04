"""A data directory says when it is in use, and a restore replaces what a backup holds in one go.

Before: `restore --force` rewrote the database under a running server; a second `serve` on the same
directory marked the first one's sends as cut off before it found its ports taken; a restore that broke off
halfway (a full disk) left the new database beside the old plugin data; and files newer than the backup
stayed, next to a journal that had never heard of them."""

import asyncio
import shutil

import pytest

from doorman import backup, datalock, server
from conftest import Agent, make_engine


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.delenv("DOORMAN_VAULT_KEY", raising=False)
    engine = make_engine(tmp_path)
    engine.vault.set("mail", "password", "hunter2")
    agent = Agent(engine)
    note_id = agent.call("notes.create", {"title": "Plan", "body": "as of the backup"})["result"]["id"]
    made = backup.make_backup(engine.config.data_dir, None, tmp_path / "backups")
    return engine, agent, note_id, made


def test_restore_refuses_while_doorman_runs_on_the_directory_even_with_force(world):
    engine, agent, note_id, made = world
    with datalock.hold(engine.config.data_dir):  # what `doorman-admin serve` holds while it runs
        with pytest.raises(backup.BackupError, match="already running") as refused:
            backup.restore(made, engine.config.data_dir, force=True)
        assert "stop it" in str(refused.value)
    backup.restore(made, engine.config.data_dir, force=True)  # stopped: now it goes


def test_a_second_server_on_the_same_directory_stops_before_it_touches_anything(world):
    engine, agent, note_id, made = world
    out = agent.call("notes.send_copy", {"id": note_id, "to": "anna@example.org"})
    engine.journal.update(out["entry_id"], status="sending")  # the running server is in the middle of a send
    with datalock.hold(engine.config.data_dir):
        with pytest.raises(datalock.InUse, match="already running"):
            asyncio.run(server.serve(engine))
    assert engine.journal.get(out["entry_id"])["status"] == "sending"  # not marked "cut off"


def test_restore_sets_aside_what_was_there_and_leaves_nothing_newer_behind(world):
    engine, agent, note_id, made = world
    data = engine.config.data_dir
    later = agent.call("notes.create", {"title": "Later", "body": "after the backup"})["result"]["id"]
    assert (data / "plugins" / "notes" / f"{later}.json").exists()
    (data / "vault.key").write_text("the key stays")  # never in a backup, never touched by a restore
    (data / "archive").mkdir(exist_ok=True)
    (data / "archive" / "contract.pdf").write_bytes(b"the file archive isn't in a backup either")

    result = backup.restore(made, data, force=True)
    assert not (data / "plugins" / "notes" / f"{later}.json").exists()  # the journal doesn't know it
    assert (data / "plugins" / "notes" / f"{note_id}.json").exists()
    assert (data / "vault.key").read_text() == "the key stays"
    assert (data / "archive" / "contract.pdf").exists()
    aside = result["set_aside"]
    assert aside.parent == data and (aside / "doorman.db").exists()
    assert (aside / "plugins" / "notes" / f"{later}.json").exists()  # still there to pick from
    assert not list(data.glob(".restore-*"))  # no staging folder left


def test_a_restore_that_breaks_off_leaves_the_directory_as_it_was(world, monkeypatch):
    engine, agent, note_id, made = world
    data = engine.config.data_dir
    later = agent.call("notes.create", {"title": "Later", "body": "after the backup"})["result"]["id"]
    before = {p.relative_to(data): p.read_bytes() for p in sorted(data.rglob("*"))
              if p.is_file() and p.name != datalock.NAME and not p.name.endswith(("-wal", "-shm"))}
    copy2, copied = shutil.copy2, []

    def disk_full(source, dest, **kw):
        copied.append(dest)
        if len(copied) == 2:
            raise OSError(28, "No space left on device")
        return copy2(source, dest, **kw)

    monkeypatch.setattr(backup.shutil, "copy2", disk_full)
    with pytest.raises(backup.BackupError, match="nothing was changed"):
        backup.restore(made, data, force=True)
    monkeypatch.undo()
    after = {p.relative_to(data): p.read_bytes() for p in sorted(data.rglob("*"))
             if p.is_file() and p.name != datalock.NAME and not p.name.endswith(("-wal", "-shm"))}
    assert after == before
    assert (data / "plugins" / "notes" / f"{later}.json").exists()
    assert not list(data.glob(".restore-*")) and not list(data.glob(".before-restore-*"))


def test_restore_into_an_empty_directory_sets_nothing_aside(world, tmp_path):
    engine, agent, note_id, made = world
    result = backup.restore(made, tmp_path / "fresh")
    assert result["set_aside"] is None
    assert sorted(p.name for p in (tmp_path / "fresh").iterdir() if p.name != datalock.NAME) == [
        "doorman.db", "plugins", "vault.enc"]
