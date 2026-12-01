"""Global_Steering_File installer (Requirement 9).

Writes a static Markdown template to ``~/.kiro/steering/homelab-profile.md``.
The template never reads the real Host_Inventory and contains only placeholder
aliases, so no real names, emails, IPs or secrets can leak into it.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .safety import confirm

STEERING_FILENAME = "homelab-profile.md"

STEERING_TEMPLATE = """---
inclusion: always
---

# Homelab profile

## Environment

- Workstation: KDE Neon on a BMAX B9.
- Local Raspberry Pi network, referenced by SSH alias and Role_Tag
  (aliases and roles taken from `hosts.example.yml`):

  | Alias | Role_Tag |
  |-------|----------|
  | `mcpserver` | `mcp` |
  | `pidata` | `backup-data` |
  | `nextcloudpi` | `nextcloud` |
  | `pimonitor` | `monitoring` |
  | `openvoice` | `voice` |

- Hosts are reachable as `mcpserver.local`, `pidata.local`, and so on.
  `mcpserver.local` runs the MCP server; `pidata.local` holds the data and
  the Existing_Backup.
- A NextCloudPi instance holds the private notes.

## Language preferences

- The user is Spanish-speaking.
- Reply in the language of the prompt.
- Main tools: Python, Linux, Raspberry Pi, and Terraform.

## Privacy convention

- Track `*.example` templates in git; git-ignore the real files.
- Never commit passwords, tokens, private keys, IP addresses, or NextCloudPi
  note contents.
- Copy secrets between machines with `scp`; never commit them.
- `*.local` hostnames are allowed in tracked documents.

## Private configuration and backup

- Real values (inventory, keys, tokens) live in the Private_Config_Dir,
  outside any git repository.
- The Existing_Backup on `pidata.local` covers the Private_Config_Dir.

## Extended documentation

- Extended documentation and private details are in the `homelab` folder of
  the NextCloudPi instance. Do not copy its contents into tracked files.

## Agent behavior rules

- Confirm with the user before running any Destructive_Command (deleting or
  overwriting data, partitioning, reboot or power off, firewall, user, or SSH
  changes).
- Use SSH aliases, not raw hostnames or IP addresses.
- Use key-based authentication only.
- Never reuse the Admin_Key for MCP; the MCP_Key is a separate key.
"""


def steering_path() -> Path:
    """Path of the Global_Steering_File under the current user's HOME."""
    return Path.home() / ".kiro" / "steering" / STEERING_FILENAME


def install_steering_profile(
    force: bool = False,
    *,
    confirm_fn: Callable[[str], bool] | None = None,
) -> Path:
    """Write the Global_Steering_File and return its path.

    Creates ``~/.kiro/steering/`` if absent. An existing file is overwritten
    only when ``force`` is True or the user confirms; otherwise it is left
    untouched.
    """
    path = steering_path()
    if path.exists() and not force:
        ask = confirm_fn or confirm
        if not ask(f"{path} ya existe. ¿Sobrescribir?"):
            return path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(STEERING_TEMPLATE, encoding="utf-8")
    return path
