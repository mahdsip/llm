"""Deployment_Plan orchestration over remote_exec/scp (Requirements 2.10, 12).

This module only orchestrates: SSH/scp handling lives in remote_tools and the
confirmation/redaction/audit logic lives in safety.
"""
from __future__ import annotations

import posixpath
import re
import shlex
from dataclasses import dataclass
from typing import Any

from strands import tool

from . import remote_tools, safety
from .errors import HostNotFoundError
from .remote_tools import remote_exec, remote_file_transfer

_EXIT_OK = "[exit code: 0]"
_EXIT_RE = re.compile(r"\[exit code: (-?\d+)\]\s*$")
_SERVICE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@:-]*$")
_JOURNAL_LINES = 30
_EXISTS = "MYAGENT_EXISTS"
_MISSING = "MYAGENT_MISSING"
_PASS_STATUS = "active"


@dataclass(frozen=True)
class DeployStep:
    description: str
    command: str
    target_alias: str
    target_path: str | None = None
    # (local_path, remote_path) when the step is an scp upload (secrets/files).
    upload: tuple[str, str] | None = None


def confirm(prompt_text: str) -> bool:
    """Seam over safety.confirm so tests can count/replace confirmations."""
    return safety.confirm(prompt_text)


# ------------------------------------------------------------------ helpers
def _succeeded(output: str) -> bool:
    m = _EXIT_RE.search(output or "")
    return bool(m) and int(m.group(1)) == 0


def _strip_exit(output: str) -> str:
    return _EXIT_RE.sub("", output or "").strip()


def _parse_steps(alias: str, steps: Any) -> list[DeployStep] | str:
    """Validate raw step dicts. Returns steps, or an error string."""
    if not isinstance(steps, list) or not steps:
        return "[Error] El plan de despliegue debe tener al menos un paso."
    parsed: list[DeployStep] = []
    for i, raw in enumerate(steps, 1):
        if not isinstance(raw, dict):
            return f"[Error] Paso {i}: debe ser un objeto con 'description' y 'command'."
        description = str(raw.get("description", "")).strip()
        command = str(raw.get("command", "")).strip()
        target_path = raw.get("target_path") or None
        upload_raw = raw.get("upload")
        upload = None
        if upload_raw:
            try:
                upload = (str(upload_raw["local_path"]), str(upload_raw["remote_path"]))
            except (KeyError, TypeError):
                return f"[Error] Paso {i}: 'upload' requiere 'local_path' y 'remote_path'."
        if not description or not (command or upload):
            return f"[Error] Paso {i}: requiere 'description' y 'command' (o 'upload')."
        if command and safety.redact(command) != command:
            return (
                f"[Error] Paso {i}: el comando parece contener un secreto. "
                "Los secretos deben transferirse con scp (campo 'upload'), "
                "nunca en la línea de comandos."
            )
        parsed.append(
            DeployStep(
                description,
                command,
                alias,
                str(target_path) if target_path else None,
                upload,
            )
        )
    return parsed


def _describe(step: DeployStep) -> str:
    if step.upload:
        return f"scp {step.upload[0]} -> {step.upload[1]}"
    return step.command


def _render_plan(alias: str, steps: list[DeployStep]) -> str:
    lines = [f"Plan de despliegue para {alias} ({len(steps)} pasos):"]
    for i, step in enumerate(steps, 1):
        lines.append(f"  {i}. {step.description}")
        lines.append(f"       {_describe(step)}")
    return safety.redact("\n".join(lines))


def _path_exists(alias: str, path: str) -> bool:
    out = remote_exec(alias, f"test -e {shlex.quote(path)} && echo {_EXISTS} || echo {_MISSING}")
    return _EXISTS in (out or "")


def _run_step(alias: str, step: DeployStep) -> str:
    if step.upload:
        return remote_file_transfer(alias, step.upload[0], step.upload[1], "upload")
    return remote_exec(alias, step.command)


class _PlanApproved:
    """Plan-level approval replaces per-command safe-mode prompts; destructive
    commands are still confirmed individually by safety.gate."""

    def __enter__(self):
        self._prev = safety.is_safe_mode()
        safety.set_safe_mode(False)

    def __exit__(self, *exc):
        safety.set_safe_mode(self._prev)
        return False


# --------------------------------------------------------------- smoke check
def classify_status(status: str) -> bool:
    """True iff a `systemctl is-active` status indicates a running service."""
    return (status or "").strip().lower() == _PASS_STATUS


def _smoke_check(alias: str, service_name: str) -> tuple[bool, str]:
    if not _SERVICE_RE.match(service_name or ""):
        return False, f"[Error] Nombre de servicio no válido: {service_name!r}"
    svc = shlex.quote(service_name)
    out = remote_exec(alias, f"systemctl is-active {svc}")
    status = (_strip_exit(out).splitlines() or [""])[-1]
    if _succeeded(out) and classify_status(status):
        return True, f"Smoke check OK: {service_name} está activo en {alias}."
    report = [
        f"Smoke check FALLÓ: {service_name} en {alias} "
        f"(estado: {safety.redact(status) or 'desconocido'})."
    ]
    log = remote_exec(alias, f"journalctl -u {svc} -n {_JOURNAL_LINES} --no-pager")
    report.append("Extracto del journal:\n" + safety.redact(_strip_exit(log)))
    report.append("No se aplicarán más cambios.")
    return False, "\n".join(report)


@tool
def deploy_smoke_check(alias: str, service_name: str) -> str:
    """Verifica un servicio desplegado con `systemctl is-active` en el host.

    Si falla, incluye un extracto del journal y no se hacen más cambios.

    Args:
        alias: Alias del Pi_Host en el inventario.
        service_name: Nombre de la unidad systemd a verificar.

    Returns:
        Resultado (OK/FALLÓ) con extracto del journal si falla.
    """
    try:
        return _smoke_check(alias, service_name)[1]
    except Exception as exc:
        return f"[Error] {safety.redact(str(exc))}"


# ------------------------------------------------------------------ the plan
@tool
def deploy_plan(
    alias: str, steps: list[dict], service_name: str = ""
) -> str:
    """Muestra el plan de despliegue completo, pide una aprobación y lo ejecuta.

    Cada paso es un dict con 'description' y 'command'; opcionalmente
    'target_path' (archivo que escribe; si existe se pide confirmación para
    sobrescribir) o 'upload' ({'local_path','remote_path'}) para transferir
    secretos con scp. Se detiene en el primer fallo.

    Args:
        alias: Alias del Pi_Host destino.
        steps: Lista de pasos del plan.
        service_name: Si se indica, se ejecuta un smoke check al terminar.

    Returns:
        Resumen del despliegue o un mensaje de error/rechazo.
    """
    try:
        inventory = remote_tools._load_inventory()
        try:
            host = inventory.get(alias)
        except HostNotFoundError:
            return remote_tools._unknown_alias_error(alias, inventory)
        if not host.deployment_allowed:
            return (
                f"[Rechazado] El host '{alias}' tiene deployment_allowed=false; "
                "no se realizará ningún despliegue en él. "
                "Cambia el flag deployment_allowed en el inventario si quieres permitirlo."
            )
        parsed = _parse_steps(alias, steps)
        if isinstance(parsed, str):
            return parsed

        plan_text = _render_plan(alias, parsed)
        if not confirm(plan_text):
            return safety.REJECTION_MESSAGE

        done: list[str] = []
        with _PlanApproved():
            for i, step in enumerate(parsed, 1):
                if step.target_path and _path_exists(alias, step.target_path):
                    if not confirm(
                        f"⚠ {alias}: {step.target_path} ya existe y el paso {i} "
                        f"('{step.description}') lo sobrescribirá."
                    ):
                        return _summary(done, f"Paso {i} cancelado: no se sobrescribió {step.target_path}. Plan detenido.")
                out = _run_step(alias, step)
                if not _succeeded(out):
                    detail = safety.redact(_strip_exit(out) or out or "")
                    return _summary(
                        done,
                        f"Paso {i} FALLÓ ({step.description}): {detail}\n"
                        "Plan detenido; no se ejecutaron más pasos.",
                    )
                done.append(f"{i}. {step.description}")
            if service_name:
                ok, report = _smoke_check(alias, service_name)
                return _summary(done, report)
        return _summary(done, "Despliegue completado. Ejecuta deploy_smoke_check para verificar el servicio.")
    except Exception as exc:
        return f"[Error] {safety.redact(str(exc))}"


def _summary(done: list[str], tail: str) -> str:
    head = "Pasos completados:\n  " + "\n  ".join(done) if done else "Ningún paso completado."
    return f"{head}\n{tail}"


# ---------------------------------------------------------- step templates
def _stage_name(service: str, label: str) -> str:
    # Relative path: scp places it in the SSH user's home, not world-readable /tmp.
    return f".myagent-stage-{service}-{label}"


def service_user_step(alias: str, service: str, home: str | None = None) -> dict:
    """Idempotent dedicated, non-login system user for `service` (Req 12.2, 12.4)."""
    user = shlex.quote(service)
    home = home or f"/var/lib/{service}"
    return {
        "description": f"Crear usuario de servicio dedicado '{service}'",
        "command": (
            f"id -u {user} >/dev/null 2>&1 || sudo useradd --system "
            f"--home-dir {shlex.quote(home)} --create-home "
            f"--shell /usr/sbin/nologin {user}"
        ),
    }


def config_file_steps(
    service: str, local_path: str, remote_path: str
) -> list[dict]:
    """Upload a config/secret file with scp and install it mode 600 owned by the
    service user. The content never appears on any command line (Req 12.4, 12.6)."""
    stage = _stage_name(service, "config")
    user = shlex.quote(service)
    return [
        {
            "description": f"Transferir configuración de {service} con scp",
            "upload": {"local_path": local_path, "remote_path": stage},
        },
        {
            "description": f"Instalar {remote_path} (modo 600, propietario {service})",
            "command": (
                f"sudo install -d -o {user} -g {user} {shlex.quote(posixpath.dirname(remote_path) or '.')} && "
                f"sudo install -m 600 -o {user} -g {user} {shlex.quote(stage)} "
                f"{shlex.quote(remote_path)} && rm -f {shlex.quote(stage)}"
            ),
            "target_path": remote_path,
        },
    ]


def systemd_unit_steps(
    service: str, exec_start: str, description: str | None = None
) -> list[dict]:
    """Install a systemd unit running as the dedicated user, then enable it."""
    unit_path = f"/etc/systemd/system/{service}.service"
    unit = (
        "[Unit]\n"
        f"Description={description or service}\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        f"User={service}\n"
        f"Group={service}\n"
        f"ExecStart={exec_start}\n"
        "Restart=on-failure\n"
        "NoNewPrivileges=true\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )
    return [
        {
            "description": f"Instalar unidad systemd {service}.service",
            "command": (
                f"printf %s {shlex.quote(unit)} | sudo tee {shlex.quote(unit_path)} >/dev/null"
            ),
            "target_path": unit_path,
        },
        {
            "description": f"Recargar systemd y habilitar {service}",
            "command": f"sudo systemctl daemon-reload && sudo systemctl enable --now {shlex.quote(service)}",
        },
    ]


def python_venv_steps(
    service: str,
    venv_dir: str,
    local_requirements: str,
    python: str = "python3",
) -> list[dict]:
    """Create a venv owned by the service user and install dependencies with
    `--require-hashes` (the requirements file must pin hashes) (Req 12.5)."""
    stage = _stage_name(service, "requirements")
    remote_req = f"{venv_dir.rstrip('/')}/requirements.txt"
    user = shlex.quote(service)
    venv = shlex.quote(venv_dir)
    return [
        {
            "description": "Transferir requirements con hashes",
            "upload": {"local_path": local_requirements, "remote_path": stage},
        },
        {
            "description": f"Crear virtualenv en {venv_dir} y copiar requirements",
            "command": (
                f"sudo install -d -o {user} -g {user} {venv} && "
                f"sudo install -m 644 -o {user} -g {user} {shlex.quote(stage)} {shlex.quote(remote_req)} && "
                f"rm -f {shlex.quote(stage)} && "
                f"sudo -u {user} {shlex.quote(python)} -m venv {venv}"
            ),
        },
        {
            "description": "Instalar dependencias verificadas por hash",
            "command": (
                f"sudo -u {user} {shlex.quote(venv_dir.rstrip('/') + '/bin/pip')} install "
                f"--require-hashes --no-deps -r {shlex.quote(remote_req)}"
            ),
        },
    ]


def install_service_steps(
    alias: str,
    service: str,
    exec_start: str,
    local_config: str | None = None,
    remote_config: str | None = None,
    python_venv_dir: str | None = None,
    local_requirements: str | None = None,
) -> list[dict]:
    """Full step list: user, optional venv, config (mode 600), systemd unit."""
    steps = [service_user_step(alias, service)]
    if python_venv_dir:
        if not local_requirements:
            raise ValueError("local_requirements es obligatorio para un servicio Python")
        steps += python_venv_steps(service, python_venv_dir, local_requirements)
    if local_config:
        steps += config_file_steps(
            service, local_config, remote_config or f"/etc/{service}/{service}.conf"
        )
    steps += systemd_unit_steps(service, exec_start)
    return steps
