# Feature: homelab-cli-agent, Property 22: Confirming a parked action calls exactly the matching Internal_Confirm_Tool
"""**Validates: Requirements 5.13**

Uses the real home-mcp parked shape: the result holds
`confirmation: {confirmation_token, confirm_tool, ...}` and the confirm tool
takes `confirmation_token` (design.md still says `action_id`).
"""
from __future__ import annotations

import json
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from agent.homelab.mcp_client import MCPClientManager, RawCallResult, ToolSpec
from agent.homelab.mcp_tools import run_mcp_tool
from agent.homelab.models import MCPServerEntry

_prefix = st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=6)
_token = st.text(alphabet="0123456789abcdef", min_size=12, max_size=24).map(lambda s: "tok" + s)
_args = st.dictionaries(st.text(min_size=1, max_size=5), st.integers() | st.text(max_size=5), max_size=3)


class FakeTransport:
    def __init__(self, specs: list[ToolSpec], parked_json: str) -> None:
        self._specs = specs
        self._parked_json = parked_json
        self.calls: list[tuple[str, dict]] = []

    def start(self) -> None:
        pass

    def list_tools(self) -> list[ToolSpec]:
        return list(self._specs)

    def call_tool(self, name, args, timeout):
        self.calls.append((name, dict(args)))
        if name.endswith("_confirm_action"):
            return RawCallResult(is_error=False, text="done")
        return RawCallResult(is_error=False, text=self._parked_json)

    def close(self) -> None:
        pass


@st.composite
def scenario(draw):
    prefixes = draw(st.lists(_prefix, min_size=1, max_size=3, unique=True))
    target = draw(st.sampled_from(prefixes))
    token = draw(_token)
    tool = f"{target}_set_thing"
    confirm_tool = f"{target}_confirm_action"
    parked = json.dumps(
        {
            "status": "pending_confirmation",
            "confirmation": {
                "confirmation_token": token,
                "confirm_tool": confirm_tool,
                "action": "set",
                "devices": ["light.x"],
            },
        }
    )
    specs = [ToolSpec(tool)] + [ToolSpec(f"{p}_confirm_action") for p in prefixes]
    return tool, confirm_tool, token, parked, specs


def _run(sc, args, approve):
    tool, _confirm_tool, _token_value, parked, specs = sc
    transport = FakeTransport(specs, parked)
    entry = MCPServerEntry("srv", "h.local", "u", Path("/k"), Path("/kh"), "cmd")
    mgr = MCPClientManager([entry], transport_factory=lambda e: transport)
    mgr.connect_all()
    prompts: list[str] = []

    def fake_confirm(text: str) -> bool:
        prompts.append(text)
        return approve

    text = run_mcp_tool(mgr, "srv", tool, args, confirm_fn=fake_confirm)
    return text, transport, prompts


@settings(max_examples=100)
@given(sc=scenario(), args=_args)
def test_approved_parked_action_calls_exactly_matching_confirm_tool_once(sc, args):
    tool, confirm_tool, token, _parked, _specs = sc
    text, transport, prompts = _run(sc, args, approve=True)

    confirm_calls = [c for c in transport.calls if c[0].endswith("_confirm_action")]
    assert confirm_calls == [(confirm_tool, {"confirmation_token": token})]
    assert [c[0] for c in transport.calls] == [tool, confirm_tool]
    assert not text.startswith("[Error]")
    assert prompts  # the human was asked


@settings(max_examples=100)
@given(sc=scenario(), args=_args)
def test_rejected_parked_action_calls_no_confirm_tool(sc, args):
    tool, _confirm_tool, _token_value, _parked, _specs = sc
    _text, transport, _prompts = _run(sc, args, approve=False)
    assert [c[0] for c in transport.calls] == [tool] or transport.calls == []
    assert not [c for c in transport.calls if c[0].endswith("_confirm_action")]


@settings(max_examples=100)
@given(sc=scenario(), args=_args)
def test_token_and_confirm_tool_not_leaked_to_llm(sc, args):
    _tool, confirm_tool, token, _parked, _specs = sc
    text, _transport, _prompts = _run(sc, args, approve=True)
    assert token not in text
    assert confirm_tool not in text
