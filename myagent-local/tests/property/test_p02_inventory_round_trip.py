# Feature: homelab-cli-agent, Property 2: Host_Inventory round-trips through save/load
"""**Validates: Requirements 2.2**"""
from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

_text = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",)),
    min_size=1,
    max_size=20,
).filter(lambda s: s.strip() != "")
_label = st.from_regex(r"[A-Za-z0-9]([A-Za-z0-9-]{0,10}[A-Za-z0-9])?", fullmatch=True)

_host = st.builds(
    PiHost,
    alias=_text,
    hostname=_label.map(lambda s: f"{s}.local"),
    ssh_user=_text,
    role=_text,
    deployment_allowed=st.booleans(),
)
_hosts = st.lists(_host, max_size=8, unique_by=lambda h: h.alias)


@settings(max_examples=200, deadline=None)
@given(hosts=_hosts)
def test_inventory_round_trips_through_save_load(hosts):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "hosts.yml"
        HostInventory(hosts).save(path)
        loaded = HostInventory.load(path)
        assert loaded.hosts() == hosts
