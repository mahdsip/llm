"""Private_Config_Dir location, creation, and permission checks."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

from .errors import PrivateConfigInGitRepoError

ENV_VAR = "MYAGENT_HOMELAB_DIR"
DIR_MODE = 0o700
FILE_MODE = 0o600


@dataclass(frozen=True)
class PermissionFinding:
    path: Path
    expected_mode: int
    actual_mode: int
    passed: bool
    is_dir: bool


def _is_inside_git_repo(path: Path) -> bool:
    """True if `path` or any ancestor contains a `.git` entry (dir or file)."""
    current = path
    while True:
        try:
            if (current / ".git").exists():
                return True
        except OSError:
            pass  # unsearchable directory (e.g. mode 000): no readable .git
        if current.parent == current:
            return False
        current = current.parent


def private_config_dir() -> Path:
    """Return Private_Config_Dir without creating it.

    Uses MYAGENT_HOMELAB_DIR if set, else ~/.config/myagent-homelab.
    Raises PrivateConfigInGitRepoError if it lies inside a git repository.
    """
    override = os.environ.get(ENV_VAR)
    if override:
        path = Path(override).expanduser()
    else:
        path = Path.home() / ".config" / "myagent-homelab"
    path = Path(os.path.abspath(path))
    if _is_inside_git_repo(path):
        raise PrivateConfigInGitRepoError(path)
    return path


def ensure_private_config_dir() -> Path:
    """Create Private_Config_Dir with mode 700 if absent and return it."""
    path = private_config_dir()
    path.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    os.chmod(path, DIR_MODE)
    return path


def check_permissions() -> list[PermissionFinding]:
    """Check the directory is 700 and every file in it is 600.

    Returns one finding per checked entry (directory first); a missing
    directory yields an empty list.
    """
    path = private_config_dir()
    if not path.is_dir():
        return []
    findings: list[PermissionFinding] = []

    def _mode(p: Path) -> int:
        return stat.S_IMODE(p.lstat().st_mode)

    mode = _mode(path)
    findings.append(PermissionFinding(path, DIR_MODE, mode, mode == DIR_MODE, True))
    try:
        children = sorted(path.iterdir())
    except OSError:
        return findings  # directory not listable (wrong mode already reported)
    for child in children:
        if child.is_dir() and not child.is_symlink():
            continue
        mode = _mode(child)
        findings.append(
            PermissionFinding(child, FILE_MODE, mode, mode == FILE_MODE, False)
        )
    return findings
