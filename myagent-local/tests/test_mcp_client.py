"""Tests for MCP_Client settings and argv builder (Req 5.1, 5.2, 5.3, 5.10, 5.18)."""
import stat
from pathlib import Path

import pytest
from hypothesis import given, strategies as st

from agent.homelab.mcp_client import build_ssh_argv, load_settings, save_settings
from agent.homelab.models import MCPServerEntry


def _entry(alias="familia", timeout=20):
    return MCPServerEntry(
        alias=alias,
        hostname="mcpserver.local",
        ssh_user="mcp",
        mcp_key_path=Path("/k/mcp"),
        known_hosts_path=Path("/k/kh"),
        command="familia-mcp",
        timeout_seconds=timeout,
    )


def test_argv_has_required_options():
    argv = build_ssh_argv(_entry())
    assert argv[0] == "ssh"
    assert argv[argv.index("-i") + 1] == "/k/mcp"
    assert argv[argv.index("-F") + 1] == "none"
    for opt in (
        "BatchMode=yes",
        "StrictHostKeyChecking=yes",
        "UserKnownHostsFile=/k/kh",
        "ServerAliveInterval=30",
    ):
        assert argv[argv.index(opt) - 1] == "-o"
    assert argv[-2:] == ["mcp@mcpserver.local", "familia-mcp"]


@given(
    alias=st.from_regex(r"[a-z]{1,8}", fullmatch=True),
    timeout=st.integers(1, 600),
)
def test_argv_pure_and_independent_of_timeout(alias, timeout):
    assert build_ssh_argv(_entry(alias, timeout)) == build_ssh_argv(_entry(alias, 20))


def test_round_trip_multiple_entries_and_mode(tmp_path):
    path = tmp_path / "mcp_servers.yml"
    entries = [_entry("a", 5), _entry("b", 20)]
    save_settings(entries, path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_settings(path) == entries


def test_default_timeout_and_missing_file(tmp_path):
    assert load_settings(tmp_path / "none.yml") == []
    path = tmp_path / "s.yml"
    path.write_text(
        "- alias: x\n  hostname: h.local\n  ssh_user: u\n"
        "  mcp_key_path: /k\n  known_hosts_path: /kh\n  command: c\n"
    )
    assert load_settings(path)[0].timeout_seconds == 20


def test_invalid_entries_rejected(tmp_path):
    path = tmp_path / "s.yml"
    path.write_text("- alias: x\n")
    with pytest.raises(ValueError):
        load_settings(path)


# ---- Task 7.2: MCPClientManager (fake transport; no ssh) ----
import json
import logging
import time

from agent.homelab.mcp_client import MCPClientManager, RawCallResult, ToolSpec


class FakeTransport:
    def __init__(self, tools, fail_start=False, delay=0.0, raise_on_call=None, text="ok"):
        self.tools, self.fail_start, self.delay = tools, fail_start, delay
        self.raise_on_call, self.text = raise_on_call, text
        self.calls = []

    def start(self):
        if self.fail_start:
            raise RuntimeError("Host key verification failed")

    def list_tools(self):
        return [ToolSpec(n, f"d-{n}", {"type": "object"}) for n in self.tools]

    def call_tool(self, name, args, timeout):
        self.calls.append((name, args, timeout))
        if self.delay:
            time.sleep(self.delay)
        if self.raise_on_call:
            raise self.raise_on_call
        return RawCallResult(False, self.text)

    def close(self):
        pass


def _mgr(transports, entries=None):
    entries = entries or [_entry(a) for a in transports]
    return MCPClientManager(entries, lambda e: transports[e.alias])


def test_list_tools_hides_confirm_tools_and_groups_by_alias():
    m = _mgr({"a": FakeTransport(["x", "ha_confirm_action"]), "b": FakeTransport(["y"])})
    m.connect_all()
    out = m.list_tools()
    assert {k: [t.name for t in v] for k, v in out.items()} == {"a": ["x"], "b": ["y"]}
    assert out["a"][0].description == "d-x"


def test_connect_all_isolates_failures_with_one_warning(caplog):
    ok = FakeTransport(["x"])
    m = _mgr({"bad": FakeTransport(["z"], fail_start=True), "good": ok})
    with caplog.at_level(logging.WARNING):
        connected = m.connect_all()
    assert list(connected) == ["good"]
    warns = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warns) == 1 and "bad" in warns[0].getMessage()
    assert "good" in m.list_tools() and "bad" not in m.list_tools()


def test_call_tool_rejects_unlisted_and_confirm_without_forwarding():
    t = FakeTransport(["x", "ha_confirm_action"])
    m = _mgr({"a": t})
    m.connect_all()
    for name in ("nope", "ha_confirm_action", "other_confirm_action"):
        r = m.call_tool("a", name, {})
        assert not r.ok and name in r.output
    assert m.call_tool("zzz", "x", {}).ok is False
    assert t.calls == []


def test_call_tool_forwards_with_entry_timeout():
    t = FakeTransport(["x"])
    m = MCPClientManager([_entry("a", timeout=7)], lambda e: t)
    m.connect_all()
    r = m.call_tool("a", "x", {"k": 1})
    assert r.ok and r.output == "ok"
    assert t.calls == [("x", {"k": 1}, 7)]


def test_call_tool_timeout_and_exception_return_errors():
    slow = FakeTransport(["x"], delay=1.5)
    m = MCPClientManager([_entry("a", timeout=1)], lambda e: slow)
    m.connect_all()
    r = m.call_tool("a", "x", {})
    assert not r.ok and "timed out" in r.output
    boom = FakeTransport(["x"], raise_on_call=RuntimeError("boom"))
    m2 = _mgr({"a": boom})
    m2.connect_all()
    r2 = m2.call_tool("a", "x", {})
    assert not r2.ok and "boom" in r2.output


def test_parked_action_detected_and_confirmed_once():
    parked = json.dumps({"results": [], "confirmation": {"confirmation_token": "42", "confirm_tool": "ha_confirm_action", "action": "turn_on", "devices": ["Lamp"]}})
    t = FakeTransport(["ha_set", "ha_confirm_action"], text=parked)
    m = _mgr({"a": t})
    m.connect_all()
    r = m.call_tool("a", "ha_set", {})
    assert r.is_parked_action and r.confirm_tool_name == "ha_confirm_action" and r.action_id == "42"
    t.calls.clear()
    c = m.confirm_parked_action("a", r.confirm_tool_name, r.action_id)
    assert c.ok
    assert t.calls == [("ha_confirm_action", {"confirmation_token": "42"}, 20)]
    assert not m.confirm_parked_action("a", "ha_set", "42").ok
    assert not m.confirm_parked_action("a", "zz_confirm_action", "1").ok
