"""One-line MCP unavailable warning in list-tools and chat (Req 5.15, 5.5). Fakes only."""
from __future__ import annotations

import pytest

from agent import main as cli

REASON = "Permission denied (publickey)"


class FailingManager:
    def __init__(self):
        self._entries = {"mcpserver": object()}
        self.failures = {"mcpserver": REASON}
        self.closed = False

    def connect_all(self):
        return {}

    def list_tools(self):
        return {}

    def close(self):
        self.closed = True


def test_text_is_single_line_with_alias_and_reason():
    text = cli._mcp_unavailable_text("mcpserver", REASON)
    assert "\n" not in text and "'mcpserver'" in text and text.endswith(REASON)


def test_text_without_reason_has_no_dangling_colon():
    text = cli._mcp_unavailable_text("mcpserver", "")
    assert "'mcpserver'" in text and text.endswith(".") and not text.endswith(":")


@pytest.fixture
def failing(monkeypatch):
    from agent.homelab import mcp_client

    monkeypatch.setattr(mcp_client, "MCPClientManager", FailingManager)


def test_list_tools_prints_exactly_one_warning_line(failing, capsys):
    assert cli._cmd_list_tools(None) == 0
    cap = capsys.readouterr()
    lines = [ln for ln in (cap.out + cap.err).splitlines() if "mcpserver" in ln or REASON in ln]
    assert len(lines) == 1
    assert "'mcpserver'" in lines[0] and REASON in lines[0]
    assert "Traceback" not in cap.out + cap.err


def test_chat_wiring_prints_exactly_one_warning_line(failing, capsys):
    tools, manager = cli._mcp_tools()
    cap = capsys.readouterr()
    lines = [ln for ln in cap.out.splitlines() if ln.strip()]
    assert len(lines) == 1 and "'mcpserver'" in lines[0] and REASON in lines[0]
    assert "Traceback" not in cap.out + cap.err
