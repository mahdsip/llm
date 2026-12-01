"""CLI wiring helpers: homelab tools, MCP warnings, notes path, system prompt.
Fakes only; no chat, Ollama or ssh."""
from __future__ import annotations

import re

import pytest

from agent import main as cli
from agent.homelab import mcp_client, mcp_tools


class FakeManager:
    entries: dict = {}
    connected: list = []
    raise_on_init: Exception | None = None
    raise_on_connect: Exception | None = None

    def __init__(self):
        if self.raise_on_init:
            raise self.raise_on_init
        self._entries = dict(self.entries)
        self.closed = False

    def connect_all(self):
        if self.raise_on_connect:
            raise self.raise_on_connect
        return {a: object() for a in self.connected}

    def close(self):
        self.closed = True


@pytest.fixture
def fake_mcp(monkeypatch):
    FakeManager.entries = {}
    FakeManager.connected = []
    FakeManager.raise_on_init = None
    FakeManager.raise_on_connect = None
    monkeypatch.setattr(mcp_client, "MCPClientManager", FakeManager)
    monkeypatch.setattr(mcp_tools, "build_mcp_tools", lambda m, c: ["tool"])
    return FakeManager


# ---------------------------------------------------------------- homelab tools
def test_homelab_tools_without_inventory_prints_message(private_dir, capsys):
    assert cli._homelab_tools() == []
    out = capsys.readouterr().out
    assert str(private_dir / "hosts.yml") in out.replace("\n", "")
    assert "myagent host init" in out


def test_homelab_tools_with_inventory_returns_four_tools(private_dir):
    (private_dir / "hosts.yml").write_text(
        "- alias: pidata\n  hostname: pidata.local\n  ssh_user: pi\n  role: data\n  deployment_allowed: false\n"
    )
    (private_dir / "hosts.yml").chmod(0o600)
    tools = cli._homelab_tools()
    assert len(tools) == 4


# -------------------------------------------------------------------- MCP tools
def test_mcp_tools_no_entries(fake_mcp):
    assert cli._mcp_tools() == ([], None)


def test_mcp_tools_invalid_config_warns(fake_mcp, capsys):
    fake_mcp.raise_on_init = ValueError("bad yaml")
    assert cli._mcp_tools() == ([], None)
    assert "Aviso" in capsys.readouterr().out


def test_mcp_tools_warns_for_unreachable_server(fake_mcp, capsys):
    fake_mcp.entries = {"up": 1, "down": 2}
    fake_mcp.connected = ["up"]
    tools, manager = cli._mcp_tools()
    out = capsys.readouterr().out
    assert tools == ["tool"] and manager is not None
    assert "'down'" in out and "'up'" not in out


def test_mcp_tools_connect_failure_closes_manager(fake_mcp, capsys):
    fake_mcp.entries = {"a": 1}
    fake_mcp.raise_on_connect = RuntimeError("boom")
    tools, manager = cli._mcp_tools()
    assert (tools, manager) == ([], None)
    assert "boom" in capsys.readouterr().out


# ------------------------------------------------------------------- notes path
def test_notes_path_unset_is_none(private_dir, monkeypatch):
    monkeypatch.delenv(cli.NOTES_ENV_VAR, raising=False)
    assert cli._notes_path() is None


def test_notes_path_from_env(private_dir, tmp_path, monkeypatch):
    notes = tmp_path / "notes"
    notes.mkdir()
    monkeypatch.setenv(cli.NOTES_ENV_VAR, str(notes))
    assert cli._notes_path() == notes


def test_notes_path_env_not_a_directory_is_none(private_dir, tmp_path, monkeypatch):
    monkeypatch.setenv(cli.NOTES_ENV_VAR, str(tmp_path / "missing"))
    assert cli._notes_path() is None


def test_notes_path_from_config_file(private_dir, tmp_path, monkeypatch):
    monkeypatch.delenv(cli.NOTES_ENV_VAR, raising=False)
    notes = tmp_path / "mounted"
    notes.mkdir()
    (private_dir / cli.NOTES_CONFIG_FILENAME).write_text(f"{notes}\n")
    assert cli._notes_path() == notes


def test_notes_path_env_overrides_config_file(private_dir, tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (private_dir / cli.NOTES_CONFIG_FILENAME).write_text(str(a))
    monkeypatch.setenv(cli.NOTES_ENV_VAR, str(b))
    assert cli._notes_path() == b


# ---------------------------------------------------------------- system prompt
def test_system_prompt_mentions_nextcloudpi_homelab_notes():
    assert "NextCloudPi" in cli.SYSTEM_PROMPT
    assert "homelab" in cli.SYSTEM_PROMPT


def test_system_prompt_without_notes_is_unchanged():
    assert cli._system_prompt() == cli.SYSTEM_PROMPT


def test_system_prompt_with_notes_appends_path(tmp_path):
    prompt = cli._system_prompt(tmp_path)
    assert prompt.startswith(cli.SYSTEM_PROMPT)
    assert str(tmp_path) in prompt


def test_system_prompt_has_no_private_data():
    text = cli.SYSTEM_PROMPT
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text)  # no IPv4
    assert not re.search(r"[\w-]+\.local\b", text)  # no hostnames
    assert not re.search(r"(?i)(password|passwd|token|secret)\s*[:=]\s*\S", text)
    assert "BEGIN" not in text and "PRIVATE KEY" not in text
