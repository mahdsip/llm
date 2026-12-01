# Feature: homelab-cli-agent, Property 19: Internal_Confirm_Tool names are always rejected from LLM-initiated calls
"""**Validates: Requirements 5.14**"""
from __future__ import annotations

from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from agent.homelab.mcp_client import MCPClientManager, RawCallResult, ToolSpec
from agent.homelab.mcp_tools import run_mcp_tool
from agent.homelab.models import MCPServerEntry

_prefix = st.text(alphabet="abcdefghijklmnopqrstuvwxyz_-0123456789", max_size=12)
_confirm_names = _prefix.map(lambda s: s + "_confirm_action")
_args = st.dictionaries(st.text(max_size=5), st.integers() | st.text(max_size=5), max_size=3)


class FakeTransport:
    def __init__(self, specs: list[ToolSpec]) -> None:
        self._specs = specs
        self.calls: list[tuple[str, dict]] = []

    def start(self) -> None:
        pass

    def list_tools(self) -> list[ToolSpec]:
        return list(self._specs)

    def call_tool(self, name, args, timeout):
        self.calls.append((name, args))
        return RawCallResult(is_error=False, text="ok")

    def close(self) -> None:
        pass


def _manager(specs: list[ToolSpec]):
    transport = FakeTransport(specs)
    entry = MCPServerEntry("srv", "h.local", "u", Path("/k"), Path("/kh"), "cmd")
    mgr = MCPClientManager([entry], transport_factory=lambda e: transport)
    mgr.connect_all()
    return mgr, transport


@settings(max_examples=100)
@given(name=_confirm_names, listed=st.booleans(), args=_args)
def test_confirm_tool_names_rejected_and_never_forwarded(name, listed, args):
    specs = [ToolSpec("ha_status")] + ([ToolSpec(name)] if listed else [])
    mgr, transport = _manager(specs)

    result = mgr.call_tool("srv", name, args)
    assert result.ok is False
    assert name in result.output
    assert not result.is_parked_action

    # Same through the LLM-facing wrapper (must not prompt, must not forward).
    def no_prompt(_text: str) -> bool:
        raise AssertionError("no confirmation expected")

    text = run_mcp_tool(mgr, "srv", name, args, confirm_fn=no_prompt)
    assert text.startswith("[Error]")
    assert name in text

    assert transport.calls == []


@settings(max_examples=100)
@given(name=_prefix.filter(lambda s: not s.endswith("_confirm_action") and s))
def test_regular_listed_tool_is_still_forwarded(name):
    mgr, transport = _manager([ToolSpec(name)])
    assert mgr.call_tool("srv", name, {}).ok is True
    assert transport.calls == [(name, {})]
