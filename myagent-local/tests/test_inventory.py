from __future__ import annotations

import stat

import pytest

from agent.homelab.errors import (
    AmbiguousRoleError,
    HostNotFoundError,
    InventoryFileMissingError,
)
from agent.homelab.inventory import HostInventory, init_inventory
from agent.homelab.models import PiHost


def _host(alias="a", role="r", hostname=None, allowed=False):
    return PiHost(alias, hostname or f"{alias}.local", "u", role, allowed)


def test_load_missing_names_path_and_command(private_dir):
    with pytest.raises(InventoryFileMissingError) as exc:
        HostInventory.load()
    msg = str(exc.value)
    assert str(private_dir / "hosts.yml") in msg
    assert "myagent host init" in msg


def test_save_load_roundtrip_and_mode(tmp_path):
    p = tmp_path / "hosts.yml"
    inv = HostInventory([_host("b", "x", allowed=True), _host("a", "y")])
    inv.save(p)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    assert HostInventory.load(p).hosts() == inv.hosts()


def test_get_unknown_lists_aliases():
    inv = HostInventory([_host("a"), _host("b")])
    with pytest.raises(HostNotFoundError) as exc:
        inv.get("zzz")
    assert "['a', 'b']" in str(exc.value)


def test_resolve_role_unique_ambiguous_missing():
    inv = HostInventory([_host("a", "mon"), _host("b", "dup"), _host("c", "dup")])
    assert inv.resolve_role("mon").alias == "a"
    with pytest.raises(AmbiguousRoleError) as exc:
        inv.resolve_role("dup")
    assert exc.value.aliases == ["b", "c"]
    with pytest.raises(HostNotFoundError):
        inv.resolve_role("nope")


def test_add_preserves_existing_and_rejects_duplicate():
    inv = HostInventory([_host("a")])
    inv.add(_host("b"))
    assert inv.aliases() == ["a", "b"]
    with pytest.raises(ValueError):
        inv.add(_host("a"))


@pytest.mark.parametrize("bad", ["192.0.2.15", "host", "host.example.com", ".local", "a b.local"])
def test_rejects_non_local_hostnames(bad):
    with pytest.raises(ValueError):
        HostInventory().add(_host("a", hostname=bad))


def test_load_rejects_invalid_entries(tmp_path):
    p = tmp_path / "hosts.yml"
    p.write_text("- alias: a\n  hostname: 10.0.0.1\n  ssh_user: u\n  role: r\n  deployment_allowed: true\n")
    with pytest.raises(ValueError):
        HostInventory.load(p)


def test_init_inventory_copies_example_and_loads(private_dir):
    path = init_inventory()
    assert path == private_dir / "hosts.yml"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    inv = HostInventory.load()
    assert inv.aliases() == ["mcpserver", "nextcloudpi", "openvoice", "pidata", "pimonitor"]
    assert inv.resolve_role("monitoring").alias == "pimonitor"


def test_init_inventory_does_not_overwrite(private_dir):
    existing = private_dir / "hosts.yml"
    existing.write_text("[]\n")
    with pytest.raises(FileExistsError):
        init_inventory()
    assert existing.read_text() == "[]\n"
    init_inventory(force=True)
    assert existing.read_text() != "[]\n"
