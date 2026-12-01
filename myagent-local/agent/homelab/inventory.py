"""Host_Inventory: private YAML list of Pi_Hosts stored in Private_Config_Dir."""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import yaml

from .errors import AmbiguousRoleError, HostNotFoundError, InventoryFileMissingError
from .models import PiHost
from .private_config import FILE_MODE, ensure_private_config_dir, private_config_dir

INVENTORY_FILENAME = "hosts.yml"
EXAMPLE_FILENAME = "hosts.example.yml"
_FIELDS = ("alias", "hostname", "ssh_user", "role", "deployment_allowed")
# A single DNS label followed by ".local"; IP addresses never match.
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?\.local$")


def default_inventory_path() -> Path:
    return private_config_dir() / INVENTORY_FILENAME


def example_inventory_path() -> Path:
    """hosts.example.yml at the myagent-local project root."""
    return Path(__file__).resolve().parents[2] / EXAMPLE_FILENAME


def validate_host(host: PiHost) -> None:
    """Raise ValueError if any PiHost field is invalid."""
    for name in ("alias", "ssh_user", "role"):
        value = getattr(host, name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Host field '{name}' must be a non-empty string")
    if not isinstance(host.hostname, str) or not _HOSTNAME_RE.match(host.hostname):
        raise ValueError(
            f"Invalid hostname '{host.hostname}': must be a '<name>.local' hostname"
        )
    if not isinstance(host.deployment_allowed, bool):
        raise ValueError("Host field 'deployment_allowed' must be a boolean")


def _host_from_mapping(entry: object) -> PiHost:
    if not isinstance(entry, dict):
        raise ValueError(f"Inventory entry must be a mapping, got: {type(entry).__name__}")
    missing = [f for f in _FIELDS if f not in entry]
    if missing:
        raise ValueError(f"Inventory entry missing fields: {missing}")
    host = PiHost(**{f: entry[f] for f in _FIELDS})
    validate_host(host)
    return host


class HostInventory:
    def __init__(self, hosts: list[PiHost] | None = None, path: Path | None = None):
        self._hosts: list[PiHost] = []
        self._path = path
        for host in hosts or []:
            self.add(host)

    @classmethod
    def load(cls, path: Path | None = None) -> "HostInventory":
        """Load the inventory; raises InventoryFileMissingError if absent."""
        path = Path(path) if path is not None else default_inventory_path()
        if not path.is_file():
            raise InventoryFileMissingError(path)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if data is None:
            data = []
        if not isinstance(data, list):
            raise ValueError(f"{path}: inventory must be a YAML list of hosts")
        return cls([_host_from_mapping(e) for e in data], path=path)

    def save(self, path: Path | None = None) -> None:
        """Write the inventory as YAML with mode 600, preserving order."""
        target = Path(path) if path is not None else self._path
        if target is None:
            target = default_inventory_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        data = [{f: getattr(h, f) for f in _FIELDS} for h in self._hosts]
        text = yaml.safe_dump(data, sort_keys=False, default_flow_style=False)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(target, FILE_MODE)
        self._path = target

    def get(self, alias: str) -> PiHost:
        for host in self._hosts:
            if host.alias == alias:
                return host
        raise HostNotFoundError(alias, self.aliases())

    def resolve_role(self, role: str) -> PiHost:
        matches = [h for h in self._hosts if h.role == role]
        if not matches:
            raise HostNotFoundError(role, self.aliases())
        if len(matches) > 1:
            raise AmbiguousRoleError(role, [h.alias for h in matches])
        return matches[0]

    def aliases(self) -> list[str]:
        return sorted(h.alias for h in self._hosts)

    def hosts(self) -> list[PiHost]:
        return list(self._hosts)

    def add(self, host: PiHost) -> None:
        validate_host(host)
        if any(h.alias == host.alias for h in self._hosts):
            raise ValueError(f"Alias '{host.alias}' already exists in the inventory")
        self._hosts.append(host)


def init_inventory(force: bool = False) -> Path:
    """`myagent host init`: copy hosts.example.yml to Private_Config_Dir/hosts.yml.

    Refuses to overwrite an existing file unless force is True.
    """
    example = example_inventory_path()
    if not example.is_file():
        raise FileNotFoundError(f"Template not found: {example}")
    directory = ensure_private_config_dir()
    target = directory / INVENTORY_FILENAME
    if target.exists() and not force:
        raise FileExistsError(f"{target} already exists; not overwriting")
    shutil.copyfile(example, target)
    os.chmod(target, FILE_MODE)
    return target
