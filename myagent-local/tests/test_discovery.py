"""Unit tests for agent.homelab.discovery using fakes only (no real network)."""
import pytest

from agent.homelab.discovery import (
    DiscoveredHost,
    add_selected_to_inventory,
    normalize_local_name,
    scan_ssh_hosts,
    select_hosts,
)
from agent.homelab.inventory import HostInventory

NAMES = {
    "192.168.9.2": "pidata.local",
    "192.168.9.3": "router.lan",  # not .local -> dropped
    "192.168.9.4": None,  # unresolved -> dropped
    "192.168.9.5": "MCPServer.local.",
}


def _scan(**kw):
    calls = []

    def connector(ip, port, timeout):
        calls.append((ip, port))
        return ip in NAMES

    hosts = scan_ssh_hosts(
        "192.168.9.0/24", connector=connector, resolver=NAMES.get, **kw
    )
    return hosts, calls


def test_scan_returns_only_local_names_and_no_ips():
    hosts, calls = _scan()
    assert [h.hostname for h in hosts] == ["mcpserver.local", "pidata.local"]
    assert all(port == 22 for _, port in calls)
    assert not any("192.168" in repr(h) for h in hosts)


def test_scan_uses_injected_network_provider():
    seen = []
    scan_ssh_hosts(
        connector=lambda ip, p, t: seen.append(ip) or False,
        resolver=lambda ip: None,
        network_provider=lambda: "10.1.1.0/30",
    )
    assert sorted(seen) == ["10.1.1.1", "10.1.1.2"]


def test_scan_rejects_huge_network():
    with pytest.raises(ValueError):
        scan_ssh_hosts("10.0.0.0/8", connector=lambda *a: False, resolver=lambda ip: None)


def test_normalize_rejects_ips_and_other_domains():
    assert normalize_local_name("192.0.2.12") is None
    assert normalize_local_name("a.b.local") is None
    assert normalize_local_name("Pi.LOCAL") == "pi.local"


def test_select_hosts_defaults_to_none_and_picks_numbers():
    found = [DiscoveredHost("a.local"), DiscoveredHost("b.local")]
    out = []
    assert select_hosts(found, lambda _: "", out.append) == []
    assert select_hosts(found, lambda _: "2 9", out.append) == [found[1]]
    assert select_hosts(found, lambda _: "all", out.append) == found
    assert not any("192." in line for line in out)


def test_add_selected_only_adds_selection_and_persists(tmp_path):
    path = tmp_path / "hosts.yml"
    inv = HostInventory([], path=path)
    added = add_selected_to_inventory(
        inv, [DiscoveredHost("pidata.local")], ssh_user="pi"
    )
    assert [h.alias for h in added] == ["pidata"]
    assert HostInventory.load(path).get("pidata").hostname == "pidata.local"
    # already present -> skipped, nothing nonselected added
    assert add_selected_to_inventory(inv, [DiscoveredHost("pidata.local")], "pi") == []
    assert inv.aliases() == ["pidata"]


def test_no_selection_leaves_inventory_untouched(tmp_path):
    path = tmp_path / "hosts.yml"
    inv = HostInventory([], path=path)
    assert add_selected_to_inventory(inv, [], "pi") == []
    assert not path.exists()
