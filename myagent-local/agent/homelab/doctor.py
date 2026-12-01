"""doctor: diagnostics and Existing_Backup path listing (Requirements 8, 11).

Every probe is injectable so tests never touch the network, ssh, or the real
HOME. The module never creates, schedules, encrypts, prunes or restores
backups (Req 8.8); `backup_paths()` only lists paths.
"""
from __future__ import annotations

import os
import shlex
import socket
import stat
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import yaml

from .errors import PrivateConfigInGitRepoError
from .inventory import HostInventory
from .mcp_client import MCPClientManager, load_settings
from .models import CheckResult, MCPServerEntry
from .private_config import check_permissions, private_config_dir
from .ssh_provision import ADMIN_KEY_NAME, MCP_KEY_NAME

BACKUP_SETTINGS_FILENAME = "backup.yml"
DEFAULT_OLLAMA_HOST = "http://localhost:11434"

OllamaProbe = Callable[[str], bool]
McpProbe = Callable[[MCPServerEntry], bool]
BackupProbe = Callable[[str], bool]


# ------------------------------------------------------------ default probes
def default_ollama_probe(host: str) -> bool:
    try:
        with urllib.request.urlopen(host.rstrip("/") + "/api/tags", timeout=5) as r:
            return 200 <= r.status < 300
    except Exception:  # noqa: BLE001
        return False


def default_mcp_probe(entry: MCPServerEntry) -> bool:
    mgr = MCPClientManager([entry])
    try:
        return entry.alias in mgr.connect_all()
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            mgr.close()
        except Exception:  # noqa: BLE001
            pass


def default_backup_probe(location: str) -> bool:
    """TCP connect to port 22 of the host part of `host` or `host:/path`."""
    host = location.split(":", 1)[0].rsplit("@", 1)[-1]
    try:
        with socket.create_connection((host, 22), timeout=5):
            return True
    except OSError:
        return False


def default_repo_root() -> Path | None:
    """Nearest ancestor of this file containing a `.git` entry."""
    for p in Path(__file__).resolve().parents:
        if (p / ".git").exists():
            return p
    return None


# ------------------------------------------------------------------- helpers
def _q(p: object) -> str:
    return shlex.quote(str(p))


def _ok(name: str) -> CheckResult:
    return CheckResult(name, True, None)


def _fail(name: str, fix: str) -> CheckResult:
    return CheckResult(name, False, fix)


def _check_ollama(host: str, probe: OllamaProbe) -> CheckResult:
    name = "Ollama reachable"
    try:
        up = bool(probe(host))
    except Exception:  # noqa: BLE001
        up = False
    return _ok(name) if up else _fail(name, "ollama serve")


def _same_key(a: Path, b: Path) -> bool:
    try:
        if a.samefile(b):
            return True
        return a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def _check_keys(ssh_dir: Path) -> list[CheckResult]:
    admin = ssh_dir / ADMIN_KEY_NAME
    mcp = ssh_dir / MCP_KEY_NAME
    out: list[CheckResult] = []
    out.append(
        _ok("Admin_Key present")
        if admin.is_file()
        else _fail("Admin_Key present", "myagent ssh-setup <alias>")
    )
    out.append(
        _ok("MCP_Key present")
        if mcp.is_file()
        else _fail("MCP_Key present", "myagent mcp-key-setup")
    )
    name = "MCP_Key separate from Admin_Key"
    if not (admin.is_file() and mcp.is_file()):
        out.append(_fail(name, "myagent mcp-key-setup"))
    elif _same_key(admin, mcp):
        out.append(_fail(name, f"rm {_q(mcp)} {_q(str(mcp) + '.pub')} && myagent mcp-key-setup"))
    else:
        out.append(_ok(name))
    return out


def _check_inventory(path: Path | None) -> CheckResult:
    name = "Host_Inventory valid"
    try:
        HostInventory.load(path)
    except PrivateConfigInGitRepoError:
        return _fail(name, "export MYAGENT_HOMELAB_DIR=~/.config/myagent-homelab")
    except FileNotFoundError:
        return _fail(name, "myagent host init")
    except Exception:  # noqa: BLE001 - malformed YAML / invalid host
        where = path if path is not None else "<Private_Config_Dir>/hosts.yml"
        return _fail(name, f"${{EDITOR:-nano}} {_q(where)}")
    return _ok(name)


def _check_mcp(
    settings_path: Path | None, probe: McpProbe
) -> list[CheckResult]:
    try:
        entries = load_settings(settings_path)
    except PrivateConfigInGitRepoError:
        return [_fail("MCP servers reachable", "export MYAGENT_HOMELAB_DIR=~/.config/myagent-homelab")]
    except Exception:  # noqa: BLE001
        return [_fail("MCP servers reachable", "myagent mcp-key-setup")]
    results: list[CheckResult] = []
    for e in entries:
        name = f"MCP server '{e.alias}' reachable"
        try:
            up = bool(probe(e))
        except Exception:  # noqa: BLE001
            up = False
        results.append(
            _ok(name)
            if up
            else _fail(name, f"ssh -F none -i {_q(e.mcp_key_path)} -o BatchMode=yes "
                             f"{_q(e.ssh_user + '@' + e.hostname)}")
        )
    return results


def _check_permissions() -> CheckResult:
    name = "Private_Config_Dir permissions (dir 700, files 600)"
    try:
        d = private_config_dir()
    except PrivateConfigInGitRepoError:
        return _fail(name, "export MYAGENT_HOMELAB_DIR=~/.config/myagent-homelab")
    if not d.is_dir():
        return _fail(name, f"mkdir -p -m 700 {_q(d)}")
    bad = [f for f in check_permissions() if not f.passed]
    if not bad:
        return _ok(name)
    cmds = [
        f"chmod {f.expected_mode:o} {_q(f.path)}" for f in bad
    ]
    return _fail(name, " && ".join(cmds))


def _check_hook(repo_root: Path | None) -> CheckResult:
    name = "Secret_Scanner pre-commit hook installed"
    fix = "myagent repo-setup"
    if repo_root is None:
        return _fail(name, fix)
    hook = repo_root / ".git" / "hooks" / "pre-commit"
    try:
        mode = hook.stat().st_mode
        text = hook.read_text(errors="replace")
    except OSError:
        return _fail(name, fix)
    if "git_secrets" in text and mode & stat.S_IXUSR:
        return _ok(name)
    return _fail(name, fix)


def _backup_location() -> str | None:
    """Optional `location` in <Private_Config_Dir>/backup.yml."""
    path = private_config_dir() / BACKUP_SETTINGS_FILENAME
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return None
    loc = data.get("location") if isinstance(data, dict) else None
    return str(loc) if loc else None


def _check_backup(probe: BackupProbe) -> CheckResult | None:
    try:
        loc = _backup_location()
    except PrivateConfigInGitRepoError:
        return None  # already reported by the permissions check
    if loc is None:
        return None
    name = f"Existing_Backup location '{loc}' reachable"
    try:
        up = bool(probe(loc))
    except Exception:  # noqa: BLE001
        up = False
    host = loc.split(":", 1)[0]
    return _ok(name) if up else _fail(name, f"ssh {_q(host)} true")


# ---------------------------------------------------------------------- API
def run_checks(
    *,
    ollama_host: str | None = None,
    ollama_probe: OllamaProbe | None = None,
    mcp_probe: McpProbe | None = None,
    backup_probe: BackupProbe | None = None,
    ssh_dir: Path | None = None,
    repo_root: Path | None = None,
    inventory_path: Path | None = None,
    mcp_settings_path: Path | None = None,
) -> list[CheckResult]:
    """Run every doctor check. Every failing result has a `fix_command`."""
    host = ollama_host or os.environ.get("OLLAMA_HOST", DEFAULT_OLLAMA_HOST)
    ssh = Path(ssh_dir) if ssh_dir is not None else Path.home() / ".ssh"
    root = repo_root if repo_root is not None else default_repo_root()

    results: list[CheckResult] = [_check_ollama(host, ollama_probe or default_ollama_probe)]
    results += _check_keys(ssh)
    results.append(_check_inventory(inventory_path))
    results += _check_mcp(mcp_settings_path, mcp_probe or default_mcp_probe)
    results.append(_check_permissions())
    results.append(_check_hook(root))
    backup = _check_backup(backup_probe or default_backup_probe)
    if backup is not None:
        results.append(backup)
    return results


def backup_paths() -> list[Path]:
    """Paths the Existing_Backup must include. SSH private keys are excluded.

    Raises PrivateConfigInGitRepoError if Private_Config_Dir is misplaced.
    """
    d = private_config_dir()
    return [
        d,
        d / "hosts.yml",
        d / "mcp_servers.yml",
        d / ".env",
        Path.home() / ".ssh" / "config",  # ssh config fragments (not keys)
        d / "audit.log",
    ]


def format_report(results: list[CheckResult]) -> str:
    """Plain-text report: PASS/FAIL per check, fix command for failures."""
    lines: list[str] = []
    for r in results:
        lines.append(f"[{'PASS' if r.passed else 'FAIL'}] {r.name}")
        if not r.passed and r.fix_command:
            lines.append(f"       fix: {r.fix_command}")
    try:
        paths = backup_paths()
    except PrivateConfigInGitRepoError:
        paths = []
    if paths:
        lines.append("")
        lines.append("Existing_Backup must include:")
        lines += [f"  {p}" for p in paths]
    return "\n".join(lines)
