"""Tests for MCP tool wrappers (Req 5.6, 5.8, 5.12, 5.13, 5.14, 5.17). Fake transport only."""
import asyncio
import json
from pathlib import Path

import pytest

from agent.homelab import mcp_tools, safety
from agent.homelab.mcp_client import MCPClientManager, RawCallResult, ToolSpec
from agent.homelab.models import MCPServerEntry

PARKED = json.dumps(
    {
        "results": [{"device": "Lamp", "status": "needs_confirmation"}],
        "confirmation": {
            "confirmation_token": "TOKEN123",
            "confirm_tool": "ha_confirm_action",
            "action": "turn_on",
            "devices": ["Lamp"],
            "instructions": "ask the user",
        },
    }
)


class FakeTransport:
    def __init__(self, tools, texts=None):
        self.tools = tools
        self.texts = texts or {}
        self.calls = []

    def start(self):
        pass

    def list_tools(self):
        return [ToolSpec(n, f"d-{n}", {"type": "object", "properties": {"x": {"type": "string"}}}) for n in self.tools]

    def call_tool(self, name, args, timeout):
        self.calls.append((name, args))
        return RawCallResult(False, self.texts.get(name, "ok"))

    def close(self):
        pass


def _manager(transport, alias="ha"):
    entry = MCPServerEntry(alias, "h.local", "u", Path("/k"), Path("/kh"), "cmd", 20)
    m = MCPClientManager([entry], lambda e: transport)
    m.connect_all()
    return m


@pytest.fixture(autouse=True)
def _env(private_dir):
    safety.set_safe_mode(False)
    yield
    safety.set_safe_mode(True)


def test_wrappers_exclude_confirm_tools_and_carry_schema():
    t = FakeTransport(["ha_control", "ha_confirm_action"])
    tools = mcp_tools.build_mcp_tools(_manager(t))
    assert [x.tool_name for x in tools] == ["ha_control"]
    assert tools[0].tool_spec["inputSchema"]["json"]["properties"] == {"x": {"type": "string"}}


def test_plain_call_forwards_and_returns_output():
    t = FakeTransport(["ha_list"], {"ha_list": "devices"})
    out = mcp_tools.run_mcp_tool(_manager(t), "ha", "ha_list", {"x": "1"}, lambda p: True)
    assert out == "devices"
    assert t.calls == [("ha_list", {"x": "1"})]


def test_safe_mode_gate_rejection_prevents_call():
    safety.set_safe_mode(True)
    t = FakeTransport(["ha_list"])
    prompts = []
    out = mcp_tools.run_mcp_tool(_manager(t), "ha", "ha_list", {}, lambda p: prompts.append(p) or False)
    assert out == safety.REJECTION_MESSAGE
    assert t.calls == [] and "ha" in prompts[0] and "ha_list" in prompts[0]


def test_parked_confirmed_calls_confirm_tool_once_and_hides_token_from_llm():
    t = FakeTransport(["ha_control", "ha_confirm_action"], {"ha_control": PARKED, "ha_confirm_action": "done"})
    prompts = []
    out = mcp_tools.run_mcp_tool(_manager(t), "ha", "ha_control", {}, lambda p: prompts.append(p) or True)
    assert t.calls == [("ha_control", {}), ("ha_confirm_action", {"confirmation_token": "TOKEN123"})]
    assert "Lamp" in prompts[-1] and "turn_on" in prompts[-1] and "TOKEN123" not in prompts[-1]
    assert "TOKEN123" not in out and "ha_confirm_action" not in out and "done" in out


def test_parked_rejected_never_calls_confirm_tool():
    t = FakeTransport(["ha_control", "ha_confirm_action"], {"ha_control": PARKED})
    out = mcp_tools.run_mcp_tool(_manager(t), "ha", "ha_control", {}, lambda p: False)
    assert [c[0] for c in t.calls] == ["ha_control"]
    assert out.startswith(mcp_tools.PARKED_REJECTED_MESSAGE) and "TOKEN123" not in out


def test_llm_cannot_invoke_confirm_tool():
    t = FakeTransport(["ha_control", "ha_confirm_action"])
    out = mcp_tools.run_mcp_tool(_manager(t), "ha", "ha_confirm_action", {"confirmation_token": "x"}, lambda p: True)
    assert out.startswith("[Error]") and t.calls == []


def test_strands_stream_returns_tool_result():
    t = FakeTransport(["ha_list"], {"ha_list": "devices"})
    tool = mcp_tools.build_mcp_tools(_manager(t), lambda p: True)[0]

    async def go():
        return [e async for e in tool.stream({"toolUseId": "1", "name": "ha_list", "input": {}}, {})]

    events = asyncio.run(go())
    res = events[-1]["tool_result"]
    assert res["status"] == "success" and res["content"] == [{"text": "devices"}]


def test_audit_log_written(private_dir):
    t = FakeTransport(["ha_list"])
    mcp_tools.run_mcp_tool(_manager(t), "ha", "ha_list", {}, lambda p: True)
    assert "ha_list" in (private_dir / safety.AUDIT_LOG_NAME).read_text()
