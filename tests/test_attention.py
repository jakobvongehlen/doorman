"""Needs attention: a lasting problem hidden until it's fixed stays hidden, and one muted stays muted."""

import sqlite3

import pytest

from doorman import clock
from doorman.db import Database
from doorman.plugin_api import Denied


def pushes(engine, title):
    return engine.db.one("SELECT COUNT(*) AS n FROM notifications WHERE title=?", (title,))["n"]


def listed(engine):
    return [item["title"] for item in engine.attention_list()]


def test_a_plugin_hidden_until_it_works_doesnt_come_back_at_the_next_check(engine):
    """The hourly check finds the plugin still broken: no new entry, no new push. Once it passes, the next
    failure is told again."""
    engine.attention("plugin", "whatsapp", "whatsapp isn't working", "not linked")
    [item] = engine.attention_stacked()
    assert item["lasting"] is True
    assert engine.dismiss_attention(item["id"])
    assert listed(engine) == [] and not engine.dismiss_attention(item["id"])  # hidden once is enough
    for _ in range(3):  # the hourly check, still broken
        clock.advance(3600)
        assert not engine.attention("plugin", "whatsapp", "whatsapp isn't working", "not linked")
    assert listed(engine) == [] and pushes(engine, "whatsapp isn't working") == 1
    # the status page still knows it's broken
    assert [(a["kind"], a["ref"]) for a in engine.attention_open()] == [("plugin", "whatsapp")]

    engine.resolve_attention("plugin", "whatsapp")  # it works again
    engine.attention("plugin", "whatsapp", "whatsapp isn't working", "logged out")
    assert listed(engine) == ["whatsapp isn't working"] and pushes(engine, "whatsapp isn't working") == 2


def test_hiding_a_plugin_covers_its_jobs_until_all_of_it_works(engine):
    engine.attention("plugin", "whatsapp", "whatsapp isn't working", "not linked")
    engine.dismiss_attention(engine.attention_list()[0]["id"])
    engine.attention("job", "whatsapp.sync", "whatsapp.sync keeps failing", "not linked")
    assert listed(engine) == [] and pushes(engine, "whatsapp.sync keeps failing") == 0
    engine.resolve_attention("job", "whatsapp.sync")  # the job worked once, the login check still fails
    engine.attention("job", "whatsapp.sync", "whatsapp.sync keeps failing", "not linked")
    assert listed(engine) == []
    engine.resolve_attention("job", "whatsapp.sync")
    engine.resolve_attention("plugin", "whatsapp")
    engine.attention("job", "whatsapp.sync", "whatsapp.sync keeps failing", "again")
    assert listed(engine) == ["whatsapp.sync keeps failing"]


def test_a_hidden_backup_failure_stays_hidden_on_the_next_nights_until_a_backup_works(engine):
    engine.attention("backup_failed", "2026-12-06", "The backup failed", "Permission denied")
    engine.dismiss_attention(engine.attention_list()[0]["id"])
    engine.attention("backup_failed", "2026-12-07", "The backup failed", "Permission denied")
    engine.attention("backup_old", "backup", "No backup for 36 hours", "")
    engine.resolve_attention("backup_old", "backup")  # a check while the last good one was still recent
    assert listed(engine) == [] and pushes(engine, "The backup failed") == 1
    for row in engine.attention_open():  # a backup worked: run_backup resolves every failed night
        engine.resolve_attention(row["kind"], row["ref"])
    engine.attention("backup_failed", "2026-12-09", "The backup failed", "disk full")
    assert listed(engine) == ["The backup failed"] and pushes(engine, "The backup failed") == 2


def test_muted_problems_are_never_listed_or_pushed_and_can_be_unmuted(engine):
    engine.attention("backup_failed", "2026-12-06", "The backup failed", "Permission denied")
    [item] = engine.attention_list()
    assert engine.mute_attention(item["id"]) == {"ok": True, "group": "backup"}
    assert listed(engine) == []
    for day in ("2026-12-07", "2026-12-08"):
        engine.attention("backup_failed", day, "The backup failed", "Permission denied")
    engine.attention("backup_copy", "copy", "The backup wasn't copied off the host", "rclone exited with 1")
    for row in engine.attention_open():  # even after a good night, it stays muted
        engine.resolve_attention(row["kind"], row["ref"])
    engine.attention("backup_failed", "2026-12-09", "The backup failed", "disk full")
    assert listed(engine) == [] and pushes(engine, "The backup failed") == 1
    assert pushes(engine, "The backup wasn't copied off the host") == 0
    [muted] = engine.muted_attention()
    assert muted["group"] == "backup" and muted["title"] == "Backup problems" and muted["now"] is True
    assert engine.status()["muted"] == [muted]
    assert engine.status()["backup"]["problem"] == "The backup failed"  # the status page still says so

    engine.unmute_attention("backup")
    assert listed(engine) == ["The backup failed"] and engine.muted_attention() == []
    with pytest.raises(Denied):
        engine.unmute_attention("backup")


def test_notices_about_the_accounts_safety_cant_be_muted_or_hidden(engine):
    engine.attention("passkey", "added:1", "New passkey added: Laptop", "")
    [item] = engine.attention_stacked()
    assert item["lasting"] is False
    with pytest.raises(Denied, match="safety"):
        engine.mute_attention(item["id"])
    assert engine.dismiss_attention(item["id"])  # Done: gone
    assert engine.attention_open() == []


def test_a_job_failure_dismissed_before_the_upgrade_stays_hidden(tmp_path):
    path = tmp_path / "doorman.db"
    Database(path).conn.close()
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO settings(key, value) VALUES('job_dismissed:mail.archive', '2026-12-01T00:00:00Z')")
    conn.execute("PRAGMA user_version=11")
    conn.commit()
    conn.close()
    database = Database(path)
    assert database.get_setting("attention_quiet:plugin:mail") == "2026-12-01T00:00:00Z"
    assert database.get_setting("job_dismissed:mail.archive") is None
