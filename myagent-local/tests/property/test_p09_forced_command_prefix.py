# Feature: homelab-cli-agent, Property 9: The MCP forced-command entry always wraps the configured command
"""**Validates: Requirements 3.10**

Command alphabet covered:
* Main property: any non-empty single-line command containing neither `"` nor
  `\\` (the characters build_mcp_authorized_line must escape to keep the
  authorized_keys option well-formed). For these the line starts with the
  literal `restrict,command="` immediately followed by the exact command.
* Escaping property: any non-empty single-line command (including `"` and
  `\\`). The line starts with the prefix followed by the command with `\\`
  and `"` backslash-escaped; unescaping the quoted value gives back the exact
  command. design.md's literal "exact command string" wording cannot hold
  verbatim for these characters without producing a broken/injectable line.
Commands containing CR/LF are rejected (ValueError) and are out of scope.
"""
from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from agent.homelab.ssh_provision import build_mcp_authorized_line

PREFIX = 'restrict,command="'
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAItestkey mcp"

_no_newline = st.characters(blacklist_characters="\r\n", blacklist_categories=("Cs",))
safe_commands = st.text(_no_newline.filter(lambda c: c not in '"\\'), min_size=1, max_size=80)
any_commands = st.text(_no_newline, min_size=1, max_size=80)


@settings(max_examples=200, deadline=None)
@given(cmd=safe_commands)
def test_prefix_wraps_exact_command(cmd: str) -> None:
    line = build_mcp_authorized_line(KEY, cmd)
    assert line.startswith(PREFIX + cmd)
    assert line == f'{PREFIX}{cmd}" {KEY}'


def _unquote(rest: str) -> tuple[str, str]:
    out, i = [], 0
    while rest[i] != '"':
        if rest[i] == "\\":
            i += 1
        out.append(rest[i])
        i += 1
    return "".join(out), rest[i + 1 :]


@settings(max_examples=200, deadline=None)
@given(cmd=any_commands)
def test_prefix_wraps_command_with_escaping(cmd: str) -> None:
    line = build_mcp_authorized_line(KEY, cmd)
    assert line.startswith(PREFIX)
    escaped = cmd.replace("\\", "\\\\").replace('"', '\\"')
    assert line.startswith(PREFIX + escaped)
    value, remainder = _unquote(line[len(PREFIX) :])
    assert value == cmd
    assert remainder == f" {KEY}"


@pytest.mark.parametrize("cmd", ["", "a\nb", "a\rb"])
def test_invalid_commands_rejected(cmd: str) -> None:
    with pytest.raises(ValueError):
        build_mcp_authorized_line(KEY, cmd)
