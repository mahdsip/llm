"""Safety gating, secret redaction and audit logging (Requirement 6)."""
from __future__ import annotations

import re
import shlex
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


# Aprobación de las acciones de solo lectura para toda la conversación (respuesta "siempre").
# Las acciones de escritura nunca la usan: siempre se pregunta.
_session_read_approved: bool = False


def approve_reads_for_session(enabled: bool = True) -> None:
    global _session_read_approved
    _session_read_approved = bool(enabled)


def reads_approved_for_session() -> bool:
    return _session_read_approved


# ------------------------------------------------------- lectura / escritura
# Clasificación conservadora: un comando es de solo lectura únicamente si cada
# tramo (separado por | && || ;) empieza por un programa de esta lista, sin
# opciones que escriban y sin redirecciones a fichero. Todo lo demás es escritura.

_READ_ONLY_PROGRAMS = {
    "ls", "cat", "head", "tail", "less", "more", "wc", "grep", "egrep", "fgrep", "rg", "find",
    "stat", "file", "du", "df", "free", "uptime", "whoami", "id", "hostname", "uname", "date",
    "pwd", "echo", "printf", "which", "type", "whereis", "env", "printenv", "ps", "pgrep",
    "lsblk", "lscpu", "lsusb", "lspci", "lsmod", "ss", "netstat", "ping", "dig", "nslookup",
    "host", "getent", "journalctl", "systemctl", "git", "cut", "sort", "uniq", "tr", "awk",
    "sed", "jq", "column", "nl", "diff", "cmp", "md5sum", "sha256sum", "sha1sum", "basename",
    "dirname", "realpath", "readlink", "tree", "sensors", "vcgencmd", "ip", "docker", "ollama",
    "true", "test", "[", "cd", "sleep", "loginctl", "timedatectl", "hostnamectl", "lsof", "top",
    "nproc", "arch", "groups", "last", "w", "who", "dmesg", "zcat", "zgrep", "xxd", "od", "strings",
}
_SUBCOMMANDS = {  # programas que solo leen con estos subcomandos
    "systemctl": {"status", "is-active", "is-enabled", "is-failed", "list-units", "list-unit-files",
                  "list-timers", "show", "cat", "list-dependencies"},
    "git": {"status", "log", "diff", "show", "rev-parse", "ls-files", "blame", "shortlog",
            "describe", "remote"},
    "docker": {"ps", "images", "logs", "inspect", "stats", "version", "info"},
    "ollama": {"list", "ps", "show", "--version", "-v"},
}
_WRITE_FLAGS = {
    "find": re.compile(r"(^|\s)-(delete|exec|execdir|ok|okdir|fprint|fprintf|fls)\b"),
    "sed": re.compile(r"(^|\s)(-i|--in-place)"),
    "git": re.compile(r"(^|\s)(-d|-D|-m|-M|--delete|--move|--set-upstream|--unset|--add|--replace-all|"
                      r"add|remove|rename|set-url|prune)\b"),
    "journalctl": re.compile(r"--(vacuum|rotate|flush|sync|relinquish)"),
    "ip": re.compile(r"\b(add|del|delete|set|flush|change|replace|append)\b"),
    "awk": re.compile(r"system\s*\(|\|\s*\""),            # system() o print | "orden"
    "sed": re.compile(r"(^|\s)(-i|--in-place)|(^|[;{}/\s'])[we]\s"),  # -i, comandos w/e
    "env": re.compile(r"\S"),                                # env con argumentos ejecuta otra orden
    "top": re.compile(r"^(?!.*\s-b\b)"),  # top sin -b es interactivo
    "dmesg": re.compile(r"(^|\s)(-c|-C|--clear|--read-clear)"),
}
_SAFE_REDIRECTS = re.compile(r"\d?>\s*/dev/null|\d?>&\d|&>\s*/dev/null")


def is_read_only_command(command: str) -> bool:
    """True solo si el comando, sin duda, no modifica nada."""
    text = command.strip()
    if not text or "`" in text or "$(" in text or "<(" in text or ">(" in text:
        return False
    if re.search(r">", _SAFE_REDIRECTS.sub("", text)):
        return False
    for segment in re.split(r"\|\||&&|[|;\n]", text):
        segment = segment.strip()
        if not segment:
            continue
        try:
            words = shlex.split(segment)
        except ValueError:
            return False
        while words and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0]):
            words = words[1:]  # VAR=valor delante del comando
        if not words:
            continue
        prog, rest = words[0].rsplit("/", 1)[-1], words[1:]
        if prog not in _READ_ONLY_PROGRAMS:
            return False
        if prog in _SUBCOMMANDS:
            sub = next((w for w in rest if not w.startswith("-")), None)
            if sub is None and prog != "systemctl":
                if prog == "ollama" and rest and rest[0] in _SUBCOMMANDS["ollama"]:
                    pass
                else:
                    return False
            elif sub is not None and sub not in _SUBCOMMANDS[prog]:
                return False
        flags = _WRITE_FLAGS.get(prog)
        if flags is not None and flags.search(" ".join(rest)):
            return False
    return True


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

def confirm_choice(prompt_text: str, allow_session: bool) -> str:
    """Pregunta al usuario. Devuelve "yes", "no" o "session" (solo si allow_session)."""
    try:
        console.print(prompt_text, markup=False, highlight=False)
        if allow_session:
            answer = console.input(
                "[bold]¿Ejecutar? \\[s/N/siempre][/bold] [dim](siempre = sí a todo lo de solo lectura en esta conversación)[/dim]: "
            )
        else:
            answer = console.input("[bold]¿Ejecutar? \\[s/N][/bold] [dim](escritura: se pregunta siempre)[/dim]: ")
    except (EOFError, KeyboardInterrupt):
        return "no"
    a = answer.strip().lower()
    if allow_session and a in {"siempre", "always"}:
        return "session"
    return "yes" if a in _AFFIRMATIVE else "no"


def confirm(prompt_text: str) -> bool:
    """Ask the user; True only on an explicit affirmative answer."""
    try:
        console.print(prompt_text, markup=False, highlight=False)
        answer = console.input("[bold]¿Ejecutar? \\[s/N]:[/bold] [dim](escritura: se pregunta siempre)[/dim] ")
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.strip().lower() in _AFFIRMATIVE


def gate(
    target: str,
    command: str,
    *,
    safe_mode: bool | None = None,
    destructive: bool | None = None,
    read_only: bool | None = None,
    confirm_fn: Callable[[str], bool] | None = None,
) -> str | None:
    """Apply safe mode / destructive-command confirmation.

    Returns None when execution may proceed, or a rejection message for the
    LLM when the user declined. A confirmation is requested when safe mode is
    on or the command is destructive; the prompt shows target and full command.

    Lecturas (read_only, por defecto según is_read_only_command): se puede
    contestar "siempre" para no volver a preguntar por lecturas en la conversación.
    Escrituras y comandos destructivos: se pregunta siempre.
    """
    if safe_mode is None:
        safe_mode = _safe_mode
    if destructive is None:
        destructive = is_destructive(command)
    if read_only is None:
        read_only = is_read_only_command(command)
    read_only = read_only and not destructive
    if not (safe_mode or destructive):
        return None
    label = "⚠ DESTRUCTIVO" if destructive else ("lectura" if read_only else "⚠ ESCRITURA")
    if read_only and _session_read_approved:
        console.print(f"✓ lectura (autorizada para la conversación) {target}: {command}", markup=False, highlight=False)
        return None
    prompt = f"{label} {target}: {command}"
    if confirm_fn is not None:
        return None if confirm_fn(prompt) else REJECTION_MESSAGE
    if not read_only or confirm is not _ORIGINAL_CONFIRM:
        # Escritura (o confirm sustituido, p. ej. en tests): pregunta sí/no, sin "siempre".
        return None if confirm(prompt) else REJECTION_MESSAGE
    choice = confirm_choice(prompt, allow_session=True)
    if choice == "session":
        approve_reads_for_session(True)
        return None
    return None if choice == "yes" else REJECTION_MESSAGE


_ORIGINAL_CONFIRM = confirm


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
