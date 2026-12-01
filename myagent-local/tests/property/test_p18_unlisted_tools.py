# Feature: homelab-cli-agent, Property 18: Calling an unlisted tool is always rejected
"""**Validates: Requirements 5.7**"""
from __future__ import annotations

from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from agent.homelab.mcp_client import MCPClientManager, RawCallResult, ToolSpec
from agent.homelab.models import MCPServerEntry

_name = st.text(min_size=1, max_size=20)


class RecordingTransport:
    def __init__(self, names: list[str]) -> None:
        self._specs = [ToolSpec(name=n) for n in names]
        self.calls: list[str] = []

    def start(self) -> None:
        pass

    def list_tools(self) -> list[ToolSpec]:
        return list(self._specs)

    def call_tool(self, name, args, timeout):
        self.calls.append(name)
        return RawCallResult(is_error=False, text="ok")

    def close(self) -> None:
        pass


@settings(max_examples=100)
@given(listed=st.lists(_name, max_size=10), tool_name=_name)
def test_unlisted_tool_rejected_without_forwarding(listed, tool_name):
    if tool_name in listed:
        listed = [n for n in listed if n != tool_name]
    transport = RecordingTransport(listed)
    entry = MCPServerEntry("srv", "h.local", "u", Path("/k"), Path("/kh"), "cmd")
    mgr = MCPClientManager([entry], transport_factory=lambda e: transport)
    mgr.connect_all()

    result = mgr.call_tool("srv", tool_name, {})

    assert result.ok is False
    assert tool_name in result.output
    assert transport.calls == []
