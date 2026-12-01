"""Integration: MCPClientManager + real StrandsTransport over a local STDIO server."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from agent.homelab.mcp_client import MCPClientManager, StrandsTransport
from agent.homelab.models import MCPServerEntry

SERVER = Path(__file__).resolve().parent.parent / "fixtures" / "fake_mcp_server.py"


def _entry(timeout: int = 20) -> MCPServerEntry:
    return MCPServerEntry(
        alias="local",
        hostname="localhost",
        ssh_user="nobody",
        mcp_key_path=Path("/nonexistent/key"),
        known_hosts_path=Path("/nonexistent/kh"),
        command="unused",
        timeout_seconds=timeout,
    )


@pytest.fixture
def manager():
    argv = [sys.executable, str(SERVER)]
    mgr = MCPClientManager(
        [_entry(timeout=3)], transport_factory=lambda e: StrandsTransport(e, argv=argv)
    )
    mgr.connect_all()
    try:
        yield mgr
    finally:
        mgr.close()


def test_discovery_hides_confirm_tools(manager):
    names = {s.name for s in manager.list_tools()["local"]}
    assert names == {"ha_get_state", "ha_turn_off", "ha_hang"}


def test_tool_call_forwarded(manager):
    res = manager.call_tool("local", "ha_get_state", {"entity": "light.x"})
    assert res.ok and "light.x=on" in res.output and not res.is_parked_action


def test_confirm_tool_not_model_reachable(manager):
    res = manager.call_tool("local", "ha_confirm_action", {"confirmation_token": "tok-123"})
    assert not res.ok


def test_parked_action_confirmation_flow(manager):
    parked = manager.call_tool("local", "ha_turn_off", {"entity": "light.x"})
    assert parked.ok and parked.is_parked_action
    assert parked.confirm_tool_name == "ha_confirm_action"
    assert parked.action_id == "tok-123"
    done = manager.confirm_parked_action("local", parked.confirm_tool_name, parked.action_id)
    assert done.ok and "executed tok-123" in done.output


def test_hanging_call_times_out(manager):
    res = manager.call_tool("local", "ha_hang", {})
    assert not res.ok and "timed out" in res.output


def test_denied_server_gives_single_warning_without_traceback(capfd, caplog):
    import logging

    argv = [
        sys.executable,
        "-c",
        "import sys; sys.stderr.write('familia-mcp@host: Permission denied (publickey,password).\\n');"
        " sys.exit(255)",
    ]
    mgr = MCPClientManager(
        [_entry(timeout=3)], transport_factory=lambda e: StrandsTransport(e, argv=argv)
    )
    with caplog.at_level(logging.INFO):
        assert mgr.connect_all() == {}
    mgr.close()
    import gc

    gc.collect()
    out = capfd.readouterr()
    warnings_ = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings_) == 1
    msg = warnings_[0].getMessage()
    assert "local" in msg and "Permission denied (publickey,password)" in msg
    assert mgr.failures["local"].endswith("Permission denied (publickey,password).")
    combined = out.out + out.err
    assert "Traceback" not in combined and "ExceptionGroup" not in combined
    assert "never awaited" not in combined
    assert "Permission denied" not in combined  # ssh stderr captured, not printed
