"""Exceptions raised by the homelab package."""

from __future__ import annotations

from pathlib import Path


class InventoryFileMissingError(FileNotFoundError):
    """Host_Inventory file does not exist."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        super().__init__(
            f"Host inventory not found at {self.path}. "
            "Create it with: myagent host init"
        )


class PrivateConfigInGitRepoError(ValueError):
    """Private_Config_Dir is located inside a git repository."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        super().__init__(
            f"Private config dir {self.path} is inside a git repository. "
            "Set MYAGENT_HOMELAB_DIR to a location outside any git repository."
        )


class HostNotFoundError(KeyError):
    """No host matches the requested alias or role."""

    def __init__(self, name: str, known_aliases: list[str] | None = None):
        self.name = name
        self.known_aliases = sorted(known_aliases or [])
        super().__init__(name)

    def __str__(self) -> str:
        return f"Host '{self.name}' not found. Known aliases: {self.known_aliases}"


class AmbiguousRoleError(ValueError):
    """More than one host has the requested role."""

    def __init__(self, role: str, aliases: list[str]):
        self.role = role
        self.aliases = sorted(aliases)
        super().__init__(
            f"Role '{role}' is ambiguous; matching aliases: {self.aliases}"
        )
