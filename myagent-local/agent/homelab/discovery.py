"""Network discovery of SSH hosts (Requirements 2.4, 2.5, 7.9).

Scans a local network for hosts answering on TCP/22 using only the standard
library. Only `.local` hostnames are returned: raw IP addresses exist
transiently in memory during the scan and are never returned, persisted,
logged or printed. Hosts enter the Host_Inventory only after explicit user
selection.

The connector, resolver and local-network provider are injectable so tests
never touch the real network.
"""
from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .inventory import HostInventory, validate_host
from .models import PiHost

SSH_PORT = 22
DEFAULT_TIMEOUT = 0.5
MAX_WORKERS = 64
# Refuse to sweep anything larger than a /22 (1024 addresses).
MIN_PREFIX_LEN = 22

# connect(ip, port, timeout) -> True when the TCP port accepts a connection
Connector = Callable[[str, int, float], bool]
# resolve(ip) -> hostname or None
Resolver = Callable[[str], "str | None"]
# local_network() -> CIDR string of the workstation's network
NetworkProvider = Callable[[], str]


@dataclass(frozen=True)
class DiscoveredHost:
    """A host answering on SSH. Deliberately carries no IP address."""

    hostname: str  # "<name>.local"

    @property
    def alias(self) -> str:
        return self.hostname[: -len(".local")]


def tcp_connect(ip: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def reverse_resolve(ip: str) -> str | None:
    try:
        return socket.gethostbyaddr(ip)[0]
    except (OSError, UnicodeError):
        return None


def local_network_cidr() -> str:
    """Return the workstation's /24 network. A UDP connect sends no packets."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("192.0.2.1", 9))  # TEST-NET-1, never actually contacted
        local_ip = sock.getsockname()[0]
    return str(ipaddress.ip_network(f"{local_ip}/24", strict=False))


_LOCAL_NAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?\.local\.?$", re.IGNORECASE)


def normalize_local_name(name: str | None) -> str | None:
    """Return a lowercase `<label>.local` name, or None for anything else
    (including raw IPs, other domains and multi-label names)."""
    if not name or not _LOCAL_NAME_RE.match(name):
        return None
    return name.rstrip(".").lower()


def _targets(network_cidr: str) -> list[str]:
    net = ipaddress.ip_network(network_cidr, strict=False)
    if net.version != 4:
        raise ValueError("Only IPv4 networks are supported")
    if net.prefixlen < MIN_PREFIX_LEN:
        raise ValueError(f"Network too large to scan (minimum prefix /{MIN_PREFIX_LEN})")
    return [str(ip) for ip in net.hosts()]


def scan_ssh_hosts(
    network_cidr: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    *,
    connector: Connector = tcp_connect,
    resolver: Resolver = reverse_resolve,
    network_provider: NetworkProvider = local_network_cidr,
) -> list[DiscoveredHost]:
    """Scan for hosts answering on TCP/22 and return their `.local` names.

    Hosts that answer but have no resolvable `.local` name are dropped, so no
    IP address ever leaves this function. Result is sorted and de-duplicated.
    """
    cidr = network_cidr if network_cidr is not None else network_provider()
    addresses = _targets(cidr)

    def probe(ip: str) -> str | None:
        if not connector(ip, SSH_PORT, timeout):
            return None
        return normalize_local_name(resolver(ip))

    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, max(1, len(addresses)))) as pool:
        names = list(pool.map(probe, addresses))
    return [DiscoveredHost(n) for n in sorted({n for n in names if n})]


def select_hosts(
    discovered: Sequence[DiscoveredHost],
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
) -> list[DiscoveredHost]:
    """Show the list and let the user pick by number ("1 3", "all", or empty
    for none). Nothing is selected by default."""
    if not discovered:
        output_fn("No SSH hosts with .local names found.")
        return []
    for i, host in enumerate(discovered, 1):
        output_fn(f"{i}. {host.hostname}")
    answer = input_fn("Select hosts to add (numbers separated by spaces, 'all', or empty for none): ")
    answer = answer.strip().lower()
    if not answer:
        return []
    if answer == "all":
        return list(discovered)
    chosen: list[DiscoveredHost] = []
    for token in answer.replace(",", " ").split():
        if not token.isdigit() or not 1 <= int(token) <= len(discovered):
            output_fn(f"Ignoring invalid selection: {token}")
            continue
        host = discovered[int(token) - 1]
        if host not in chosen:
            chosen.append(host)
    return chosen


def add_selected_to_inventory(
    inventory: HostInventory,
    selected: Sequence[DiscoveredHost],
    ssh_user: str,
    role: str = "unassigned",
    save: bool = True,
) -> list[PiHost]:
    """Add explicitly selected hosts to the inventory (alias = name without
    `.local`, deployments disallowed). Hosts whose alias already exists are
    skipped. Returns the hosts actually added."""
    added: list[PiHost] = []
    for item in selected:
        host = PiHost(
            alias=item.alias,
            hostname=item.hostname,
            ssh_user=ssh_user,
            role=role,
            deployment_allowed=False,
        )
        validate_host(host)
        if host.alias in inventory.aliases():
            continue
        inventory.add(host)
        added.append(host)
    if added and save:
        inventory.save()
    return added
