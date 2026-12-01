# Feature: homelab-cli-agent, Property 4: Role resolution returns the unique match or signals ambiguity correctly
"""**Validates: Requirements 2.8, 2.9**"""
import itertools

from hypothesis import HealthCheck, given, settings, strategies as st

import pytest

from agent.homelab.errors import AmbiguousRoleError, HostNotFoundError
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

_text = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=8)
_roles = st.sampled_from(["dns", "web", "db", "mqtt", "ci"])


@st.composite
def _hosts(draw):
    n = draw(st.integers(min_value=0, max_value=8))
    aliases = draw(st.lists(_text, min_size=n, max_size=n, unique=True))
    return [
        PiHost(
            alias=a,
            hostname=f"{a}.local",
            ssh_user=draw(_text),
            role=draw(_roles),
            deployment_allowed=draw(st.booleans()),
        )
        for a in aliases
    ]


_counter = itertools.count()


@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(hosts=_hosts(), role=st.one_of(_roles, st.just("unknown-role")))
def test_role_resolution(tmp_path, hosts, role):
    # Round-trip through a YAML file under tmp_path to test the loaded inventory.
    path = tmp_path / f"case{next(_counter)}" / "hosts.yml"
    HostInventory(hosts).save(path)
    inv = HostInventory.load(path)

    matching = [h for h in hosts if h.role == role]
    if len(matching) == 1:
        assert inv.resolve_role(role) == matching[0]
    elif len(matching) > 1:
        with pytest.raises(AmbiguousRoleError) as exc:
            inv.resolve_role(role)
        assert sorted(exc.value.aliases) == sorted(h.alias for h in matching)
    else:
        with pytest.raises(HostNotFoundError):
            inv.resolve_role(role)
