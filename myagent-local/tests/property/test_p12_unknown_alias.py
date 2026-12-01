# Feature: homelab-cli-agent, Property 12: Unknown alias errors list exactly the known aliases
"""**Validates: Requirements 4.2**"""
from __future__ import annotations

from unittest import mock

from hypothesis import given, settings, strategies as st

from agent.homelab import remote_tools as rt
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

_alias = st.from_regex(r"[a-z]([a-z0-9-]{0,8}[a-z0-9])?", fullmatch=True)


@st.composite
def inventory_and_unknown(draw):
    aliases = draw(st.lists(_alias, max_size=8, unique=True))
    unknown = draw(st.text(max_size=20).filter(lambda s: s not in aliases))
    return aliases, unknown


@settings(max_examples=100, deadline=None)
@given(data=inventory_and_unknown(), use_transfer=st.booleans())
def test_unknown_alias_error_lists_sorted_known_aliases(data, use_transfer):
    aliases, unknown = data
    inv = HostInventory(
        [PiHost(a, f"{a}.local", "pi", "role", False) for a in aliases]
    )
    calls = []
    with mock.patch.object(rt, "_load_inventory", lambda: inv), mock.patch.object(
        rt.subprocess, "run", lambda *a, **k: calls.append(a)
    ):
        if use_transfer:
            out = rt.remote_file_transfer(unknown, "a", "/b", "upload")
        else:
            out = rt.remote_exec(unknown, "uptime")
    assert out.startswith("[Error]")
    assert out.endswith(f"Known aliases: {sorted(aliases)}")
    assert calls == []
