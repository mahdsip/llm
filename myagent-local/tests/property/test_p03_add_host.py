# Feature: homelab-cli-agent, Property 3: Adding a discovered host grows the inventory and preserves existing entries
"""**Validates: Requirements 2.5**"""
from __future__ import annotations

import itertools

from hypothesis import HealthCheck, given, settings, strategies as st

from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

_word = st.from_regex(r"[a-z][a-z0-9_]{0,11}", fullmatch=True).filter(
    lambda s: s not in {"true", "false", "yes", "no", "on", "off", "null", "y", "n"}
)
_hostname = st.from_regex(r"[a-z][a-z0-9-]{0,10}[a-z0-9]", fullmatch=True).map(lambda s: f"{s}.local")

pi_hosts = st.builds(
    PiHost,
    alias=_word,
    hostname=_hostname,
    ssh_user=_word,
    role=_word,
    deployment_allowed=st.booleans(),
)


@st.composite
def inventory_and_new_host(draw):
    existing = draw(st.lists(pi_hosts, max_size=8, unique_by=lambda h: h.alias))
    new = draw(pi_hosts.filter(lambda h: h.alias not in {e.alias for e in existing}))
    return existing, new


_counter = itertools.count()


@settings(max_examples=100, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=inventory_and_new_host())
def test_add_grows_inventory_and_preserves_existing(data, tmp_path):
    existing, new = data
    inv = HostInventory(existing)
    before_aliases = set(inv.aliases())
    before = {h.alias: h for h in inv.hosts()}

    inv.add(new)

    assert set(inv.aliases()) == before_aliases | {new.alias}
    assert len(inv.hosts()) == len(existing) + 1
    for alias, host in before.items():
        assert inv.get(alias) == host
    assert inv.get(new.alias) == new

    # Persisted inventory keeps the same property after a save/load round trip.
    path = tmp_path / f"run{next(_counter)}" / "hosts.yml"
    inv.save(path)
    loaded = HostInventory.load(path)
    assert set(loaded.aliases()) == before_aliases | {new.alias}
    for alias, host in before.items():
        assert loaded.get(alias) == host
    assert loaded.get(new.alias) == new
