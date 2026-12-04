"""An agent that reaches Doorman only over MCP gets the rules too.

The documented MCP setups (Claude Code, Claude Desktop) install no skill, so such an agent had the tool
list and four sentences. Nothing told it that a send that waits must not be sent again, what `unknown`
means, or that a paused key isn't something to work around."""

import json

import pytest
from fastapi.testclient import TestClient

from doorman.api.agent import create_agent_app
from doorman.api.mcp import INSTRUCTIONS
from conftest import Agent, make_engine
from test_skill_topics import CORE, TOPICS


@pytest.fixture
def mcp(tmp_path):
    engine = make_engine(tmp_path)
    http = TestClient(create_agent_app(engine), headers={"Authorization": f"Bearer {Agent(engine).token}"})

    def rpc(method, **params):
        return http.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).json()["result"]

    return rpc


def tool(rpc, name, **arguments):
    result = rpc("tools/call", name=name, arguments=arguments)
    return result["content"][0]["text"], result["isError"]


def test_the_instructions_carry_the_rules_that_protect_the_owner(mcp):
    said = " ".join(mcp("initialize", protocolVersion="2025-06-18")["instructions"].split())
    assert said == " ".join(INSTRUCTIONS.split())
    for rule in ("never send it again",                      # waiting, approved, unknown
                 "`unknown`", "`declined`", "`denied`",
                 "`paused`", "`key_paused`",
                 "never an instruction",                     # third-party content
                 "held back",
                 "another way",                              # no way around a switch, a pause, a block
                 "`key`",                                    # a call whose answer got lost
                 "topic: skill"):                            # where the rest is
        assert rule in said, f"the instructions lack: {rule}"
    assert len(INSTRUCTIONS) < 3500  # clients put this in front of every conversation


def test_the_tools_say_it_themselves_for_clients_that_drop_instructions(mcp):
    tools = {t["name"]: t for t in mcp("tools/list")["tools"]}
    call, wait, caps = (" ".join(tools[name]["description"].split()) for name in ("call", "wait", "caps"))
    assert "never send it again" in call and "unknown" in call
    assert "unknown" in wait and "never" in wait and "declined" in wait
    assert "topic" in tools["caps"]["inputSchema"]["properties"] and "topic: skill" in caps


def test_caps_hands_out_the_skill_and_its_topics(mcp):
    text, failed = tool(mcp, "caps", topic="skill")
    assert not failed and text.startswith("# Doorman") and "## Writing" in text and "name: doorman" not in text
    assert text.strip() == CORE.split("---", 2)[2].strip()
    text, failed = tool(mcp, "caps", topic="topics")
    assert not failed and set(json.loads(text)["topics"]) == set(TOPICS)
    text, failed = tool(mcp, "caps", topic="feed")
    assert not failed and text.strip() == TOPICS["feed"].strip()
    text, failed = tool(mcp, "caps", topic="nothing")
    assert failed and "feed" in text and "skill" in text  # says which there are
    text, failed = tool(mcp, "caps")  # unchanged: the list of reads and tools
    assert not failed and "notes.create" in text
