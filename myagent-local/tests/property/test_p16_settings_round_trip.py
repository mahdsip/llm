# Feature: homelab-cli-agent, Property 16: MCP_Settings_File entries round-trip through save/load
"""**Validates: Requirements 5.3**"""
from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from agent.homelab.mcp_client import load_settings, save_settings
from agent.homelab.models import MCPServerEntry

_text = st.text(
    alphabet=st.characters(blacklist_categories=("Cs", "Cc", "Zl", "Zp")),
    min_size=1,
    max_size=30,
).filter(lambda s: s.strip() != "")
_abs_path = st.lists(
    st.from_regex(r"[A-Za-z0-9_.-]{1,10}", fullmatch=True), min_size=1, max_size=4
).map(lambda parts: Path("/" + "/".join(p for p in parts if p not in (".", ".."))))

entries = st.builds(
    MCPServerEntry,
    alias=_text,
    hostname=_text,
    ssh_user=_text,
    mcp_key_path=_abs_path,
    known_hosts_path=_abs_path,
    command=_text,
    timeout_seconds=st.integers(min_value=1, max_value=10_000),
)
entry_lists = st.lists(entries, max_size=6, unique_by=lambda e: e.alias)


@settings(max_examples=150, deadline=None)
@given(items=entry_lists)
def test_settings_round_trip(items):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sub" / "mcp_servers.yml"
        save_settings(items, path)
        assert load_settings(path) == items
