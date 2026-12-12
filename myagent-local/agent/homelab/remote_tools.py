"""Remote_Exec_Tool and file transfer over SSH with the Admin_Key (Requirement 4)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from strands import tool

from . import safety
from .errors import HostNotFoundError
from .inventory import HostInventory
from .models import PiHost

CONNECT_TIMEOUT = 15
RUN_TIMEOUT = 120
OUTPUT_MAX_CHARS = 4000
ADMIN_KEY_ENV = "MYAGENT_ADMIN_KEY"
DEFAULT_ADMIN_KEY_NAME = "id_ed25519_myagent_admin"
_SSH_EXIT_CONNECT_FAILURE = 255


def admin_key_path() -> Path:
    """Path of the Admin_Key (override with MYAGENT_ADMIN_KEY)."""
    override = os.environ.get(ADMIN_KEY_ENV)
    if override:
        return Path(override).expanduser()
    return Path.home() / ".ssh" / DEFAULT_ADMIN_KEY_NAME


def _common_options(admin_key: Path | str) -> list[str]:
    return [
        "-i", str(admin_key),
        "-o", "BatchMode=yes",
        "-o", f"ConnectTimeout={CONNECT_TIMEOUT}",
    ]


def _target(host: PiHost) -> str:
    return f"{host.ssh_user}@{host.hostname}"


def build_ssh_argv(host: PiHost, command: str, admin_key: Path | str) -> list[str]:
    """argv for running `command` on `host` (Admin_Key, no password prompts)."""
    return ["ssh", *_common_options(admin_key), _target(host), command]


def build_scp_argv(
    host: PiHost,
    local_path: str,
    remote_path: str,
    direction: str,
    admin_key: Path | str,
) -> list[str]:
    """argv for an scp transfer; direction is "upload" or "download"."""
    remote = f"{_target(host)}:{remote_path}"
    if direction == "upload":
        src, dst = local_path, remote
    elif direction == "download":
        src, dst = remote, local_path
    else:
        raise ValueError(f"direction must be 'upload' or 'download', got '{direction}'")
    return ["scp", *_common_options(admin_key), "--", src, dst]


def _load_inventory() -> HostInventory:
    return HostInventory.load()


def _unknown_alias_error(alias: str, inventory: HostInventory) -> str:
    return f"[Error] {HostNotFoundError(alias, inventory.aliases())}"


def _truncate(text: str) -> str:
    if len(text) > OUTPUT_MAX_CHARS:
        return text[:OUTPUT_MAX_CHARS] + "\n… [salida truncada]"
    return text


def _audit(target: str, command: str, exit_code: int | None) -> None:
    try:
        safety.append_audit_log(target, command, exit_code)
    except Exception:
        # Audit failure must not turn a completed action into a tool crash.
        pass


def _run(argv: list[str], alias: str, shown: str, what: str) -> str:
    """Run argv, audit, and format the result. Never raises."""
    try:
        result = subprocess.run(
            argv, capture_output=True, text=True, timeout=RUN_TIMEOUT
        )
    except subprocess.TimeoutExpired:
        _audit(alias, shown, None)
        return f"[Error] {what} superó el tiempo límite de {RUN_TIMEOUT}s y fue terminado."
    output = safety.redact((result.stdout or "") + (result.stderr or ""))
    _audit(alias, shown, result.returncode)
    if result.returncode == _SSH_EXIT_CONNECT_FAILURE and what == "El comando":
        return _truncate(f"[Error] Fallo de conexión SSH con '{alias}': {output.strip()}")
    return _truncate(f"{output}\n[exit code: {result.returncode}]" if output else f"[exit code: {result.returncode}]")


@tool
def remote_exec(alias: str, command: str) -> str:
    """Ejecuta un comando en una Raspberry Pi del inventario vía SSH (Admin_Key).

    Args:
        alias: Alias del Pi_Host en el inventario.
        command: Comando de shell a ejecutar en el host remoto.

    Returns:
        Salida combinada y código de salida, o un mensaje de error.
    """
    try:
        inventory = _load_inventory()
        try:
            host = inventory.get(alias)
        except HostNotFoundError:
            return _unknown_alias_error(alias, inventory)
        safety.console.print(f"{alias}: {command}", markup=False, highlight=False)
        rejection = safety.gate(alias, command)
        if rejection is not None:
            return rejection
        argv = build_ssh_argv(host, command, admin_key_path())
        return _run(argv, alias, command, "El comando")
    except Exception as exc:
        return f"[Error] {safety.redact(str(exc))}"


@tool
def remote_file_transfer(
    alias: str, local_path: str, remote_path: str, direction: str
) -> str:
    """Transfiere un archivo entre la estación de trabajo y una Pi vía scp (Admin_Key).

    Args:
        alias: Alias del Pi_Host en el inventario.
        local_path: Ruta del archivo local.
        remote_path: Ruta del archivo en el host remoto.
        direction: "upload" (local → remoto) o "download" (remoto → local).

    Returns:
        Resultado de la transferencia o un mensaje de error.
    """
    try:
        inventory = _load_inventory()
        try:
            host = inventory.get(alias)
        except HostNotFoundError:
            return _unknown_alias_error(alias, inventory)
        argv = build_scp_argv(host, local_path, remote_path, direction, admin_key_path())
        shown = f"scp {direction} {local_path} <-> {remote_path}"
        safety.console.print(f"{alias}: {shown}", markup=False, highlight=False)
        rejection = safety.gate(alias, shown, read_only=False)
        if rejection is not None:
            return rejection
        return _run(argv, alias, shown, "La transferencia")
    except Exception as exc:
        return f"[Error] {safety.redact(str(exc))}"
