# Feature: homelab-cli-agent, Property 11: Remote execution and MCP transport never cross key identities
"""**Validates: Requirements 3.12**"""
from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

from hypothesis import assume, given, settings, strategies as st

from agent.homelab.mcp_client import build_ssh_argv as build_mcp_argv
from agent.homelab.models import MCPServerEntry, PiHost
from agent.homelab.remote_tools import (
    ADMIN_KEY_ENV,
    admin_key_path,
    build_scp_argv,
    build_ssh_argv as build_remote_argv,
)

_word = st.from_regex(r"[a-z][a-z0-9_]{0,11}", fullmatch=True)
_path = st.from_regex(r"/tmp/[a-z0-9_]{1,12}(/[a-z0-9_]{1,12}){0,2}", fullmatch=True)

hosts = st.builds(
    PiHost,
    alias=_word,
    hostname=_word.map(lambda s: f"{s}.local"),
    ssh_user=_word,
    role=st.sampled_from(["dev", "prod", "other"]),
    deployment_allowed=st.booleans(),
)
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
command = st.text(min_size=1, max_size=40).filter(lambda s: s.strip())


def _identities(argv: list[str]) -> list[str]:
    return [argv[i + 1] for i in range(len(argv) - 1) if argv[i] == "-i"]


@settings(max_examples=200, deadline=None)
@given(host=hosts, entry=entries, admin=_path, cmd=command)
def test_remote_and_mcp_argv_never_cross_keys(host, entry, admin, cmd):
    assume(admin != str(entry.mcp_key_path))
    with mock.patch.dict(os.environ, {ADMIN_KEY_ENV: admin}):
        admin_key = admin_key_path()
    assert str(admin_key) == admin

    remote = build_remote_argv(host, cmd, admin_key)
    assert _identities(remote[:-1]) == [admin]
    assert str(entry.mcp_key_path) not in remote[:-1]

    scp = build_scp_argv(host, "/var/src.txt", "/var/dst.txt", "upload", admin_key)
    assert _identities(scp) == [admin]
    assert str(entry.mcp_key_path) not in scp

    mcp = build_mcp_argv(entry)
    assert _identities(mcp[:-1]) == [str(entry.mcp_key_path)]
    assert admin not in mcp[:-1]
