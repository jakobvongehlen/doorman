"""The command's rough edges: options between fields, --out json on caps, a batch of events that only counts
as seen once the next is asked for, and `watch` templates with braces of their own and a run that hangs."""

import importlib.util
import json
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from doorman.api.agent import create_agent_app
from conftest import Agent, make_engine

CLI = Path(__file__).resolve().parent.parent / "doorman/agent_skill/scripts/doorman.py"


@pytest.fixture
def command(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)
    agent = Agent(engine)
    http = TestClient(create_agent_app(engine), headers={"Authorization": f"Bearer {agent.token}"})
    spec = importlib.util.spec_from_file_location("doorman_cli", CLI)
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setenv("DOORMAN_TOKEN", agent.token)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("DOORMAN_SESSION", raising=False)
    asked = []

    def through_app(method, path, body=None, query=None, raise_errors=False, **kw):
        asked.append((method, path, body, query))
        query = urlencode({k: v for k, v in (query or {}).items() if v is not None})
        answer = http.request(method, f"{path}?{query}" if query else path, json=body,
                              headers=kw.get("extra_headers") or {})
        if answer.status_code >= 400 and raise_errors:
            raise cli.Refused(answer.status_code, answer.json())
        return answer.json()

    monkeypatch.setattr(cli, "api", through_app)
    return engine, agent, cli, asked


# --- options and fields in any order -------------------------------------------------------------------------

def test_fields_may_come_after_an_option(command, capsys):
    engine, agent, cli, asked = command
    cli.main(["call", "notes.create", "title=Gym", "--out", "json", "body=Thu 08:00"])
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "done"
    assert asked[-1][2]["args"] == {"title": "Gym", "body": "Thu 08:00"}
    cli.main(["read", "notes.list", "--out", "json", "limit:=1"])
    assert asked[-1][2] == {"params": {"limit": 1}}
    cli.main(["search", "gym", "--out", "json", "kind=note", "thursday"])
    assert asked[-1][2]["params"] == {"kind": "note", "query": "gym thursday"}


def test_an_option_that_does_not_exist_is_still_refused(command, capsys):
    engine, agent, cli, asked = command
    with pytest.raises(SystemExit) as stopped:
        cli.main(["call", "notes.create", "title=Gym", "--nope"])
    assert stopped.value.code == 2 and "--nope" in capsys.readouterr().err and asked == []
    with pytest.raises(SystemExit):  # a word too many on a command that takes no fields
        cli.main(["status", "12", "extra"])


def test_caps_takes_out_json_like_every_other_command(command, capsys):
    engine, agent, cli, asked = command
    cli.main(["caps", "--out", "json"])
    printed = capsys.readouterr().out
    assert len(printed.strip().splitlines()) == 1 and "plugins" in json.loads(printed)
    cli.main(["caps", "--brief", "--out", "json"])
    brief = capsys.readouterr().out
    assert len(brief.strip().splitlines()) == 1 and json.loads(brief)["version"]
    cli.main(["caps", "--version", "--out", "json"])
    assert json.loads(capsys.readouterr().out) == {"version": json.loads(brief)["version"]}
    cli.main(["caps", "--brief"])  # unchanged: lines for reading
    assert "notes.create" in capsys.readouterr().out


# --- events: seen once the next batch is asked for -------------------------------------------------------------

def test_a_batch_of_events_counts_as_seen_when_the_next_is_asked_for(command, capsys):
    engine, agent, cli, asked = command
    start = engine.feed.cursor(agent.key)
    engine.tasks.create("Tidy the calendar")
    cli.main(["events"])
    assert "task_created" in capsys.readouterr().out
    assert engine.feed.cursor(agent.key) == start  # printed, and not yet marked: the output may have got lost
    cli.main(["events"])
    assert "task_created" not in capsys.readouterr().out  # asked again: the first batch was received
    assert engine.feed.cursor(agent.key) > start


def test_events_again_shows_the_last_batch_once_more(command, capsys):
    engine, agent, cli, asked = command
    engine.tasks.create("Tidy the calendar")
    cli.main(["events"])
    capsys.readouterr()
    cli.main(["events", "--again"])  # the output was cut off: the same batch, and what came since
    assert "task_created" in capsys.readouterr().out
    cli.main(["events"])
    assert "task_created" not in capsys.readouterr().out


def test_a_batch_shown_to_an_agent_that_then_lost_its_state_comes_again(command, capsys):
    engine, agent, cli, asked = command
    engine.tasks.create("Tidy the calendar")
    cli.main(["events"])
    capsys.readouterr()
    cli.events_file().unlink()  # a new container, a wiped home: nothing says the batch was received
    cli.main(["events"])
    assert "task_created" in capsys.readouterr().out


def test_peeking_marks_nothing_and_keeps_the_note_of_what_was_shown(command, capsys):
    engine, agent, cli, asked = command
    start = engine.feed.cursor(agent.key)
    engine.tasks.create("Tidy the calendar")
    cli.main(["events"])
    cli.main(["events", "--peek"])
    assert engine.feed.cursor(agent.key) == start and cli.events_file().exists()
    capsys.readouterr()
    cli.main(["events"])
    assert "task_created" not in capsys.readouterr().out


# --- watch: templates and a run that hangs --------------------------------------------------------------------

TASK = {"id": 7, "text": "it's {urgent}", "trusted": True}


class _Args:
    def __init__(self, command, timeout=0):
        self.command, self.timeout = command, timeout


def _reports(cli, monkeypatch):
    """Doorman's side of run_task: takes the "ended without reporting" report and keeps it."""
    reports = []
    monkeypatch.setattr(cli, "api", lambda method, path, body=None, **kw: reports.append(body) or {})
    return reports


def test_a_watch_template_keeps_its_own_braces_and_shell_variables(command, tmp_path, monkeypatch):
    engine, agent, cli, asked = command
    _reports(cli, monkeypatch)
    out = tmp_path / "out.txt"
    monkeypatch.setenv("WHO", "anna")
    template = (f"{sys.executable} -c 'import sys, json; print(json.dumps({{}}), sys.argv[1:])' "
                "{task_id} ${WHO} {text} > " + str(out)).replace("{{}}", "{}")
    cli.run_task(_Args(template), TASK, "s1")
    assert out.read_text().strip() == "{} ['7', 'anna', \"it's {urgent}\"]"


def test_the_events_command_template_keeps_its_braces_too(command):
    engine, agent, cli, asked = command
    assert cli.fill("jq '{n: .events | length}' <<< {events} ${HOME} {}", events="'x'") == (
        "jq '{n: .events | length}' <<< 'x' ${HOME} {}")
    assert cli.fill("echo {prompt} {task_id}", prompt="'p'", task_id=3) == "echo 'p' 3"


def test_a_run_that_hangs_is_stopped_and_reported(command, monkeypatch, capsys):
    engine, agent, cli, asked = command
    reports = _reports(cli, monkeypatch)
    began = time.monotonic()
    cli.run_task(_Args(f"{sys.executable} -c 'import time; time.sleep(60)'", timeout=1), TASK, "s1")
    assert time.monotonic() - began < 20
    assert reports[-1]["status"] == "failed" and "stopped after 1 s" in reports[-1]["summary"]
    assert "--timeout" in capsys.readouterr().err


def test_a_run_within_its_time_is_left_alone(command, monkeypatch):
    engine, agent, cli, asked = command
    reports = _reports(cli, monkeypatch)
    cli.run_task(_Args("true", timeout=30), TASK, "s1")
    assert "exit code 0" in reports[-1]["summary"]
