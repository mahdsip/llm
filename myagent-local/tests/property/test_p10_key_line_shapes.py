# Feature: homelab-cli-agent, Property 10: Admin_Key and MCP_Key installers never produce each other's line shape
"""**Validates: Requirements 3.11** (also 3.10)."""
from hypothesis import given, settings, strategies as st

from agent.homelab.ssh_provision import (
    build_admin_authorized_line,
    build_mcp_authorized_line,
)

MARKER = 'restrict,command="'

_b64 = st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/", min_size=8, max_size=80)
_comment = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789@._-", max_size=20)
_type = st.sampled_from(["ssh-ed25519", "ssh-rsa", "ecdsa-sha2-nistp256"])

keys = st.builds(
    lambda t, b, c: f"{t} {b} {c}".strip(), _type, _b64, _comment
)
commands = st.text(
    alphabet=st.characters(blacklist_characters="\r\n", blacklist_categories=("Cs",)),
    min_size=1,
    max_size=60,
).filter(lambda s: s != "")


@settings(max_examples=200)
@given(key=keys)
def test_admin_line_never_has_forced_command(key):
    line = build_admin_authorized_line(key)
    assert MARKER not in line
    assert line == key.strip()


@settings(max_examples=200)
@given(key=keys, cmd=commands)
def test_mcp_line_always_has_forced_command(key, cmd):
    line = build_mcp_authorized_line(key, cmd)
    assert MARKER in line
    assert line.startswith(MARKER)
    assert line.endswith(" " + key.strip())
    assert "\n" not in line
