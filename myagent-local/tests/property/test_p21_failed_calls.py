# Feature: homelab-cli-agent, Property 21: Failed MCP calls always return an error result instead of raising
"""**Validates: Requirements 5.11**"""
from __future__ import annotations

from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from agent.homelab.mcp_client import MCPClientManager, RawCallResult, ToolSpec
from agent.homelab.models import MCPServerEntry, ToolResult

_EXC_TYPES = [
    Exception,
    RuntimeError,
    ValueError,
    OSError,
    ConnectionError,
    BrokenPipeError,
    TimeoutError,
    KeyError,
    EOFError,
]


class FailingTransport:
    def __init__(self, exc: Exception | None, raw: RawCallResult | None, tools: list[str]):
        self.exc = exc
        self.raw = raw
        self.tools = tools

    def start(self) -> None:
        pass

    def list_tools(self) -> list[ToolSpec]:
        return [ToolSpec(name=t) for t in self.tools]

    def call_tool(self, name: str, args: dict, timeout: float) -> RawCallResult:
        if self.exc is not None:
            raise self.exc
        assert self.raw is not None
        return self.raw

    def close(self) -> None:
        pass


def _manager(transport: FailingTransport) -> MCPClientManager:
    entry = MCPServerEntry(
        alias="srv",
        hostname="h.local",
        ssh_user="u",
        mcp_key_path=Path("/nonexistent/key"),
        known_hosts_path=Path("/nonexistent/kh"),
        command="cmd",
        timeout_seconds=5,
    )
    mgr = MCPClientManager([entry], transport_factory=lambda e: transport)
    mgr.connect_all()
    return mgr


tool_names = st.text(
    alphabet=st.characters(min_codepoint=97, max_codepoint=122), min_size=1, max_size=12
)


@settings(max_examples=100, deadline=None)
@given(
    exc_type=st.sampled_from(_EXC_TYPES),
    message=st.text(max_size=60),
    tool=tool_names,
    args=st.dictionaries(st.text(min_size=1, max_size=8), st.integers(), max_size=3),
)
def test_transport_exception_returns_error_result(exc_type, message, tool, args):
    mgr = _manager(FailingTransport(exc_type(message), None, [tool]))
    result = mgr.call_tool("srv", tool, args)
    assert isinstance(result, ToolResult)
    assert result.ok is False
    assert isinstance(result.output, str) and result.output.strip() != ""


@settings(max_examples=100, deadline=None)
@given(text=st.text(max_size=60), tool=tool_names)
def test_error_result_from_server_returns_error_result(text, tool):
    mgr = _manager(FailingTransport(None, RawCallResult(is_error=True, text=text), [tool]))
    result = mgr.call_tool("srv", tool, {})
    assert result.ok is False
    assert result.output.strip() != ""
