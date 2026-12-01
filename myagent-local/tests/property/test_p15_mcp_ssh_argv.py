# Feature: homelab-cli-agent, Property 15: SSH argv for MCP servers always carries the required option set
"""**Validates: Requirements 5.2**"""
from __future__ import annotations

from pathlib import Path

from hypothesis import given, settings, strategies as st

from agent.homelab.mcp_client import build_ssh_argv
from agent.homelab.models import MCPServerEntry

_word = st.from_regex(r"[a-z][a-z0-9_]{0,11}", fullmatch=True)
_path = st.from_regex(r"/tmp/[a-z0-9_]{1,12}(/[a-z0-9_]{1,12}){0,2}", fullmatch=True)
entries = st.builds(
    MCPServerEntry,
    alias=_word,
    hostname=_word.map(lambda s: f"{s}.local"),
    ssh_user=_word,
    mcp_key_path=_path.map(Path),
    known_hosts_path=_path.map(Path),
    command=st.text(min_size=1, max_size=60).filter(lambda s: s.strip()),
    timeout_seconds=st.integers(min_value=1, max_value=600),
)


def _pairs(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i in range(len(argv) - 1) if argv[i] == flag]


@settings(max_examples=200, deadline=None)
@given(entry=entries)
def test_mcp_ssh_argv_carries_required_options(entry):
    argv = build_ssh_argv(entry)
    options = argv[:-1]  # last element is the free-form remote command
    assert argv[-1] == entry.command
    assert argv[0] == "ssh"
    assert _pairs(options, "-i") == [str(entry.mcp_key_path)]
    assert _pairs(options, "-F") == ["none"]
    o_values = _pairs(options, "-o")
    assert "BatchMode=yes" in o_values
    assert "StrictHostKeyChecking=yes" in o_values
    assert f"UserKnownHostsFile={entry.known_hosts_path}" in o_values
    assert "ServerAliveInterval=30" in o_values
