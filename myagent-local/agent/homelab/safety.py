"""Safety gating, secret redaction and audit logging (Requirement 6)."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Callable

from rich.console import Console

from .models import AuditRecord
from .private_config import ensure_private_config_dir

AUDIT_LOG_NAME = "audit.log"
REDACTION_MARKER = "[REDACTED]"
REJECTION_MESSAGE = "[Cancelado por el usuario]"
_AFFIRMATIVE = {"s", "si", "sí", "y", "yes"}

console = Console()

# Safe mode is on by default (Req 6.5); only an explicit option turns it off.
_safe_mode: bool = True


def set_safe_mode(enabled: bool) -> None:
    global _safe_mode
    _safe_mode = bool(enabled)


def is_safe_mode() -> bool:
    return _safe_mode


# ---------------------------------------------------------------- destructive

DESTRUCTIVE_PATTERNS: list[re.Pattern] = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\brm\s+(?:-[a-z]*\s+)*-[a-z]*[rf]",  # rm -rf / -r / -f
        r"\brm\s+--(?:recursive|force)\b",
        r"\bmkfs(?:\.\w+)?\b",
        r"\bdd\b(?=[^|;&]*\bof=)",
        r"\b(?:shutdown|reboot|poweroff|halt)\b",
        r"\binit\s+[06]\b",
        r"\bsystemctl\s+(?:poweroff|reboot|halt)\b",
        r"\b(?:iptables|ip6tables|nft|ufw|firewall-cmd)\b",
        r"\b(?:useradd|userdel|usermod|adduser|deluser|groupadd|groupdel)\b",
        r"\bpasswd\b",
        r"\bchpasswd\b",
        r"\bsshd_config\b",
        r"\b(?:parted|fdisk|sfdisk|gdisk|wipefs|cfdisk)\b",
        r"\bchmod\s+(?:-\w+\s+)*[0-7]*777\b",
        r">\s*/dev/(?:sd|nvme|mmcblk|disk)",
    )
]


def is_destructive(command: str) -> bool:
    """True if `command` matches any Destructive_Command pattern."""
    return any(p.search(command) for p in DESTRUCTIVE_PATTERNS)


# -------------------------------------------------------------------- confirm

def confirm(prompt_text: str) -> bool:
    """Ask the user; True only on an explicit affirmative answer."""
    try:
        console.print(prompt_text, markup=False, highlight=False)
        answer = console.input("[bold]¿Ejecutar? [s/N]:[/bold] ")
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.strip().lower() in _AFFIRMATIVE


def gate(
    target: str,
    command: str,
    *,
    safe_mode: bool | None = None,
    destructive: bool | None = None,
    confirm_fn: Callable[[str], bool] | None = None,
) -> str | None:
    """Apply safe mode / destructive-command confirmation.

    Returns None when execution may proceed, or a rejection message for the
    LLM when the user declined. A confirmation is requested when safe mode is
    on or the command is destructive; the prompt shows target and full command.
    """
    if safe_mode is None:
        safe_mode = _safe_mode
    if destructive is None:
        destructive = is_destructive(command)
    if not (safe_mode or destructive):
        return None
    ask = confirm_fn or confirm
    label = "⚠ DESTRUCTIVO" if destructive else "⚠"
    if ask(f"{label} {target}: {command}"):
        return None
    return REJECTION_MESSAGE


# --------------------------------------------------------------------- redact

_SECRET_PATTERNS: list[re.Pattern] = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL),
    re.compile(r"-----BEGIN [A-Z ]+-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(
        r"(?i)\b(?:password|passwd|pwd|token|secret|api[_-]?key|access[_-]?key)\b"
        r"""(?:\s*[=:]\s*|\s+)(?:"[^"\n]*"|'[^'\n]*'|[^\s"']+)"""
    ),
]


def redact(text: str) -> str:
    """Replace password/token/key-shaped substrings with a marker."""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(REDACTION_MARKER, text)
    return text


# ---------------------------------------------------------------------- audit

def _clean_field(value: str) -> str:
    return re.sub(r"[\t\r\n]+", " ", value)


def append_audit_log(target: str, command: str, exit_code: int | None) -> AuditRecord:
    """Append `<iso8601>\\t<target>\\t<command>\\t<exit_code>` to audit.log.

    The command is redacted here, before writing, so callers cannot leak.
    """
    record = AuditRecord(
        timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        target=_clean_field(target),
        command=_clean_field(redact(command)),
        exit_code=exit_code,
    )
    path = ensure_private_config_dir() / AUDIT_LOG_NAME
    line = "\t".join(
        [
            record.timestamp,
            record.target,
            record.command,
            "" if record.exit_code is None else str(record.exit_code),
        ]
    )
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    path.chmod(0o600)
    return record
