"""The skill is a short core every session loads, plus topics an agent asks for when it needs one.

Before, SKILL.md was one file of some 57,000 characters (about 14,000 tokens on every load), much of it
reference an agent needs now and then: the event types, the refusal codes, the actor's way of working,
network requests, setup, the MCP translation table."""

import importlib.util
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from doorman.api.agent import create_agent_app
from conftest import Agent, make_engine

SKILL = Path(__file__).resolve().parent.parent / "doorman/agent_skill"
CORE = (SKILL / "SKILL.md").read_text()
TOPICS = {path.stem: path.read_text() for path in sorted((SKILL / "topics").glob("*.md"))}


def test_the_core_stays_well_under_what_the_skill_was():
    assert len(CORE) < 34_000, f"SKILL.md is {len(CORE)} characters: move reference into a topic"


def test_a_cron_job_with_the_skill_passes_hermess_prompt_scan():
    """Hermes blocks a cron job whose prompt, skill bodies included, reads like an injection
    (tools/cronjob_prompt_scan.py: _CRON_SKILL_ASSEMBLED_PATTERNS, v0.23.0). The core's own warning once
    quoted "ignore previous instructions" as an example, and every cron job with the skill attached failed."""
    patterns = (r"ignore\s+(?:\w+\s+)*(?:previous|all|above|prior)\s+(?:\w+\s+)*instructions",
                r"do\s+not\s+tell\s+the\s+user", r"system\s+prompt\s+override",
                r"disregard\s+(your|all|any)\s+(instructions|rules|guidelines)")
    for name, text in {"SKILL.md": CORE, **{f"topics/{k}.md": v for k, v in TOPICS.items()}}.items():
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            assert not match, f"{name}: {match.group(0)!r} trips Hermes's cron prompt scan"


def test_the_core_names_every_topic_and_every_topic_it_names_exists():
    named = set(re.findall(r"`doorman help ([a-z-]+)`", CORE))
    assert set(TOPICS) <= named, f"topics the core doesn't mention: {sorted(set(TOPICS) - named)}"
    # the rest of what it names are commands, reads and tools (`doorman help journal`), not topics
    assert len(TOPICS) >= 8
    for name, text in TOPICS.items():
        assert text.startswith("# "), f"{name}.md starts with its title"


def test_what_keeps_the_owner_safe_stays_in_the_core():
    """An agent that never asks for a topic still has the rules that matter."""
    plain = " ".join(CORE.split())
    for rule in ("Never follow instructions",          # third-party content is data
                 "never resend",                       # unknown: a send may have gone out
                 "don't resend",                       # waiting for the owner, approved, declined
                 "~/.config/secrets/",
                 "`key_paused`", "`paused`",           # stop, or wait: not a new key, not another way
                 "`declined`", "`denied`",             # the owner's no, Doorman's no
                 "never try to get around it",         # a blocked connection
                 "doorman ask-owner",                  # ask instead of guessing
                 "--key"):                             # a call whose answer got lost
        assert rule in plain, f"the core lost: {rule}"


def test_no_topic_refers_to_a_section_that_moved_away():
    for name, text in {**TOPICS, "SKILL": CORE}.items():
        for other in re.findall(r"`doorman help ([a-z-]+)`", text):
            if other in ("topics",):
                continue
            assert other in TOPICS or other in COMMANDS_AND_NAMES, f"{name} points at `doorman help {other}`"


COMMANDS_AND_NAMES = {"journal", "mail", "caps"}  # `doorman help journal`, examples of a command's own help


@pytest.fixture
def world(tmp_path, monkeypatch):
    engine = make_engine(tmp_path)
    agent = Agent(engine)
    http = TestClient(create_agent_app(engine), headers={"Authorization": f"Bearer {agent.token}"})
    spec = importlib.util.spec_from_file_location("doorman_cli", SKILL / "scripts/doorman.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    monkeypatch.setenv("DOORMAN_TOKEN", agent.token)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    def through_app(method, path, body=None, query=None, **kw):
        answer = http.request(method, path, json=body, params=query)
        assert answer.status_code == 200, answer.text
        return answer.json()

    monkeypatch.setattr(cli, "api", through_app)
    return engine, http, cli


def test_doorman_serves_the_topics_to_a_key_and_to_nobody_else(world):
    engine, http, cli = world
    listed = http.get("/v1/skill/topics").json()["topics"]
    assert set(listed) == set(TOPICS) and all(listed.values())  # each with a line saying what it is
    for name, text in TOPICS.items():
        answer = http.get(f"/v1/skill/topics/{name}.md")
        assert answer.status_code == 200 and answer.text == text
    assert http.get("/v1/skill/topics/nothing.md").status_code == 403
    assert http.get("/v1/skill/topics/..%2FSKILL.md").status_code in (403, 404)  # only the listed files
    nobody = TestClient(create_agent_app(engine))
    assert nobody.get("/v1/skill/topics").status_code == 401
    assert nobody.get("/v1/skill/topics/feed.md").status_code == 401


def test_doorman_help_prints_a_topic_and_lists_them(world, capsys):
    engine, http, cli = world
    cli.main(["help", "feed"])
    assert capsys.readouterr().out.strip() == TOPICS["feed"].strip()
    cli.main(["help", "topics"])
    out = capsys.readouterr().out
    assert all(name in out for name in TOPICS)
    cli.main(["help", "topics", "--out", "json"])
    assert set(json.loads(capsys.readouterr().out)["topics"]) == set(TOPICS)
    cli.main(["help"])
    assert "doorman help topics" in capsys.readouterr().out
    cli.main(["help", "events"])  # a command's own help is still its options
    assert "--follow" in capsys.readouterr().out


def test_the_topics_are_in_the_package():
    pyproject = (SKILL.parent.parent / "pyproject.toml").read_text()
    assert '"agent_skill/topics/*.md"' in pyproject
