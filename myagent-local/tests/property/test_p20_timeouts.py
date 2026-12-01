# Feature: homelab-cli-agent, Property 20: Per-call timeout defaults to 20 seconds and honors an override
"""**Validates: Requirements 5.9, 5.10**"""
from __future__ import annotations

import threading
from pathlib import Path

from hypothesis import given, settings, strategies as st

from agent.homelab.mcp_client import (
    MCPClientManager,
    RawCallResult,
    ToolSpec,
    load_settings,
)
from agent.homelab.models import MCPServerEntry


class FakeTransport:
    def __init__(self, hang: threading.Event | None = None) -> None:
        self.timeouts: list[float] = []
        self._hang = hang

    def start(self) -> None:
        pass

    def list_tools(self) -> list[ToolSpec]:
        return [ToolSpec(name="ping")]

    def call_tool(self, name: str, args: dict, timeout: float) -> RawCallResult:
        self.timeouts.append(timeout)
        if self._hang is not None:
            self._hang.wait(5)
        return RawCallResult(is_error=False, text="pong")

    def close(self) -> None:
        pass


def _entry(timeout: float | None) -> MCPServerEntry:
    kwargs = {} if timeout is None else {"timeout_seconds": timeout}
    return MCPServerEntry(
        alias="srv",
        hostname="h.local",
        ssh_user="u",
        mcp_key_path=Path("/nonexistent/key"),
        known_hosts_path=Path("/nonexistent/kh"),
        command="cmd",
        **kwargs,
    )


def _manager(entry: MCPServerEntry, transport: FakeTransport) -> MCPClientManager:
    mgr = MCPClientManager([entry], transport_factory=lambda e: transport)
    mgr.connect_all()
    return mgr


@settings(max_examples=100, deadline=None)
@given(timeout=st.one_of(st.none(), st.integers(min_value=1, max_value=3600)))
def test_call_timeout_is_override_or_default_20(timeout):
    entry = _entry(timeout)
    transport = FakeTransport()
    res = _manager(entry, transport).call_tool("srv", "ping", {})
    assert res.ok
    assert transport.timeouts == [20 if timeout is None else timeout]


@settings(max_examples=100, deadline=None)
@given(timeout=st.one_of(st.none(), st.integers(min_value=1, max_value=3600)))
def test_settings_file_omitting_timeout_defaults_to_20(timeout, tmp_path_factory):
    path = tmp_path_factory.mktemp("mcp") / "mcp_servers.yml"
    lines = [
        "- alias: srv",
        "  hostname: h.local",
        "  ssh_user: u",
        "  mcp_key_path: /nonexistent/key",
        "  known_hosts_path: /nonexistent/kh",
        "  command: cmd",
    ]
    if timeout is not None:
        lines.append(f"  timeout_seconds: {timeout}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (entry,) = load_settings(path)
    assert entry.timeout_seconds == (20 if timeout is None else timeout)


@settings(max_examples=100, deadline=None)
@given(timeout=st.floats(min_value=0.01, max_value=0.05))
def test_hanging_call_returns_timeout_error(timeout):
    hang = threading.Event()
    transport = FakeTransport(hang)
    try:
        res = _manager(_entry(timeout), transport).call_tool("srv", "ping", {})
    finally:
        hang.set()
    assert not res.ok
    assert "timed out" in res.output
    assert transport.timeouts == [timeout]
