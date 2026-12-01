"""SSH provisioning: pure helpers (Requirement 3).

Everything here is side-effect free except `append_line_idempotent`, which
only touches the path it is given. No password is ever accepted or stored.
"""
from __future__ import annotations

from pathlib import Path

from .models import MCPServerEntry, PiHost

FORCED_COMMAND_PREFIX = 'restrict,command="'
KEY_TYPE = "ed25519"


# --- ssh config managed blocks -------------------------------------------

def _markers(alias: str) -> tuple[str, str]:
    return f"# myagent:{alias} start", f"# myagent:{alias} end"


def build_ssh_config_block(host: PiHost, key_path: Path | str) -> str:
    """Managed `Host` block for a Pi_Host, delimited by marker comments."""
    start, end = _markers(host.alias)
    return (
        f"{start}\n"
        f"Host {host.alias}\n"
        f"    HostName {host.hostname}\n"
        f"    User {host.ssh_user}\n"
        f"    IdentityFile {key_path}\n"
        f"    IdentitiesOnly yes\n"
        f"{end}\n"
    )


def upsert_managed_block(config_text: str, alias: str, block: str) -> str:
    """Return `config_text` with exactly one managed block for `alias`.

    An existing block (marker to marker, inclusive) is replaced in place;
    otherwise the block is appended. All other text is preserved verbatim.
    Applying the function twice with the same arguments equals applying it once.
    """
    start, end = _markers(alias)
    if not block.endswith("\n"):
        block += "\n"
    lines = config_text.splitlines(keepends=True)
    out: list[str] = []
    placed = False
    i = 0
    while i < len(lines):
        if lines[i].rstrip("\r\n").strip() == start:
            j = i + 1
            while j < len(lines) and lines[j].rstrip("\r\n").strip() != end:
                j += 1
            if j < len(lines):  # complete block found
                if not placed:
                    out.append(block)
                    placed = True
                i = j + 1
                continue
        out.append(lines[i])
        i += 1
    if placed:
        return "".join(out)
    result = "".join(out)
    if result and not result.endswith("\n"):
        result += "\n"
    if result.strip():
        result += "\n"
    return result + block


def write_managed_block(config_path: Path, host: PiHost, key_path: Path | str) -> bool:
    """Upsert the managed block for `host` into the file at `config_path`.

    Returns True if the file content changed.
    """
    config_path = Path(config_path)
    old = config_path.read_text() if config_path.exists() else ""
    new = upsert_managed_block(old, host.alias, build_ssh_config_block(host, key_path))
    if new == old:
        return False
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(new)
    return True


# --- authorized_keys lines -------------------------------------------------

def _clean_pubkey(public_key: str) -> str:
    key = public_key.strip()
    if not key or "\n" in key or "\r" in key:
        raise ValueError("public key must be a single non-empty line")
    return key


def build_admin_authorized_line(public_key: str) -> str:
    """Plain Admin_Key line; never carries a forced command (Req 3.11)."""
    return _clean_pubkey(public_key)


def build_mcp_authorized_line(public_key: str, mcp_command: str) -> str:
    """`restrict,command="<cmd>" <key>` Forced_Command_Entry (Req 3.10)."""
    if not mcp_command or "\n" in mcp_command or "\r" in mcp_command:
        raise ValueError("mcp command must be a single non-empty line")
    escaped = mcp_command.replace("\\", "\\\\").replace('"', '\\"')
    return f'{FORCED_COMMAND_PREFIX}{escaped}" {_clean_pubkey(public_key)}'


def key_material(public_key: str) -> str:
    """`<type> <base64>` part of a public key line, without comment/options."""
    parts = public_key.split()
    for idx, tok in enumerate(parts):
        if tok.startswith(("ssh-", "ecdsa-", "sk-")) and idx + 1 < len(parts):
            return f"{tok} {parts[idx + 1]}"
    return public_key.strip()


def append_line_idempotent(path: Path, line: str) -> bool:
    """Append `line` to the file unless an identical line exists.

    Returns True if appended. Creates the file (mode 600) when missing.
    """
    path = Path(path)
    line = line.rstrip("\r\n")
    existing = path.read_text() if path.exists() else ""
    if line in (ln.rstrip("\r") for ln in existing.split("\n")):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    with open(path, "a") as fh:
        fh.write(f"{prefix}{line}\n")
    if not existing:
        path.chmod(0o600)
    return True


def has_key_material(authorized_keys_text: str, public_key: str) -> bool:
    """True if any line already holds the same key material."""
    target = key_material(public_key)
    return any(key_material(ln) == target for ln in authorized_keys_text.splitlines() if ln.strip())


# --- argv builders ---------------------------------------------------------

def ssh_keygen_argv(key_path: Path | str, comment: str = "myagent") -> list[str]:
    """ssh-keygen argv for an Ed25519 key. No -N: ssh-keygen prompts for the
    passphrase interactively, so it never passes through this process."""
    return ["ssh-keygen", "-t", KEY_TYPE, "-f", str(key_path), "-C", comment]


def ssh_copy_id_argv(host: PiHost, pub_key_path: Path | str) -> list[str]:
    """ssh-copy-id argv; it prompts for the password itself and skips keys
    already installed."""
    return ["ssh-copy-id", "-i", str(pub_key_path), f"{host.ssh_user}@{host.hostname}"]


def ssh_verify_argv(host: PiHost, key_path: Path | str, connect_timeout: int = 15) -> list[str]:
    """No-op ssh with password auth disabled (Req 3.4)."""
    return [
        "ssh",
        "-i", str(key_path),
        "-o", "BatchMode=yes",
        "-o", "PasswordAuthentication=no",
        "-o", f"ConnectTimeout={connect_timeout}",
        f"{host.ssh_user}@{host.hostname}",
        "true",
    ]


# --- provisioning flows (Requirement 3) --------------------------------------
# Everything below talks to the outside world only through injected callables
# (`runner`, `confirm`, `echo`), so tests use fakes and never spawn ssh.

import base64
import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from typing import Callable, Mapping

ADMIN_KEY_NAME = "id_ed25519_myagent_admin"
MCP_KEY_NAME = "id_ed25519_myagent_mcp"
_USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
_HOME_RE = re.compile(r"^/[A-Za-z0-9._/-]+$")
_ALREADY_INSTALLED = 10
SSHD_DROPIN = "/etc/ssh/sshd_config.d/00-myagent-hardening.conf"


@dataclass(frozen=True)
class RunResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class InstallResult:
    ok: bool
    changed: bool
    message: str


# runner(argv, input_text=None, interactive=False) -> RunResult
# interactive=True inherits the terminal so ssh-keygen/ssh-copy-id/ssh-add can
# prompt the user directly; secrets then never pass through this process.
Runner = Callable[..., RunResult]
Confirm = Callable[[str], bool]


def default_runner(argv: list[str], input_text: str | None = None, interactive: bool = False) -> RunResult:
    if interactive:
        proc = subprocess.run(argv, input=input_text, text=True, check=False)
        return RunResult(proc.returncode)
    proc = subprocess.run(argv, input=input_text, text=True, capture_output=True, check=False, timeout=60)
    return RunResult(proc.returncode, proc.stdout, proc.stderr)


class SSHProvisioner:
    def __init__(
        self,
        ssh_dir: Path | str | None = None,
        runner: Runner = default_runner,
        confirm: Confirm | None = None,
        echo: Callable[[str], None] = print,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.ssh_dir = Path(ssh_dir) if ssh_dir is not None else Path.home() / ".ssh"
        self.runner = runner
        self.confirm = confirm or (lambda _msg: False)  # default: decline
        self.echo = echo
        self.env = os.environ if env is None else env

    # -- keys ---------------------------------------------------------------
    @property
    def admin_key_path(self) -> Path:
        return self.ssh_dir / ADMIN_KEY_NAME

    @property
    def mcp_key_path(self) -> Path:
        return self.ssh_dir / MCP_KEY_NAME

    def _ensure_key(self, path: Path, comment: str) -> Path:
        if path.exists():
            path.chmod(0o600)
            return path
        self.ssh_dir.mkdir(parents=True, exist_ok=True)
        self.ssh_dir.chmod(0o700)
        # ssh-keygen prompts for the passphrase itself (interactive).
        res = self.runner(ssh_keygen_argv(path, comment), interactive=True)
        if res.returncode != 0 or not path.exists():
            raise RuntimeError(f"ssh-keygen failed for {path.name}")
        path.chmod(0o600)
        return path

    def ensure_admin_key(self) -> Path:
        path = self._ensure_key(self.admin_key_path, "myagent-admin")
        self._add_to_agent(path)
        return path

    def ensure_mcp_key(self) -> Path:
        if self.mcp_key_path == self.admin_key_path:  # pragma: no cover
            raise RuntimeError("MCP key must differ from the admin key")
        return self._ensure_key(self.mcp_key_path, "myagent-mcp")

    def _add_to_agent(self, key_path: Path) -> bool:
        if not self.env.get("SSH_AUTH_SOCK"):
            return False
        return self.runner(["ssh-add", str(key_path)], interactive=True).returncode == 0

    @staticmethod
    def _pub(key_path: Path) -> str:
        pub = Path(str(key_path) + ".pub")
        if not pub.exists():
            raise FileNotFoundError(f"public key missing: {pub}")
        return pub.read_text().strip()

    # -- installation -------------------------------------------------------
    def install_admin_key(self, host: PiHost) -> InstallResult:
        """Install the Admin_Key via ssh-copy-id.

        ssh-copy-id prompts for the one-time password on the terminal; the
        password never reaches this process, so it cannot be stored or logged.
        ssh-copy-id skips keys that are already installed (idempotent).
        """
        pub = Path(str(self.admin_key_path) + ".pub")
        if not pub.exists():
            return InstallResult(False, False, "admin public key missing; run ensure_admin_key first")
        res = self.runner(ssh_copy_id_argv(host, pub), interactive=True)
        if res.returncode != 0:
            return InstallResult(False, False, f"ssh-copy-id failed for {host.alias}")
        return InstallResult(True, True, f"admin key installed on {host.alias}")

    def _resolve_home(self, host: PiHost, mcp_user: str) -> str:
        """Home directory of `mcp_user` on `host`, via `getent passwd`."""
        if not _USER_RE.match(mcp_user):
            raise RuntimeError(f"invalid MCP user name: {mcp_user!r}")
        res = self.runner(self._admin_ssh(host) + [f"getent passwd {shlex.quote(mcp_user)}"])
        fields = res.stdout.strip().splitlines()[0].split(":") if res.stdout.strip() else []
        if res.returncode != 0 or len(fields) < 6:
            raise RuntimeError(f"user '{mcp_user}' not found on {host.alias} (getent passwd)")
        home = fields[5]
        if not _HOME_RE.match(home) or ".." in home.split("/"):
            raise RuntimeError(f"unusable home directory for '{mcp_user}': {home!r}")
        return home

    def _admin_ssh(self, host: PiHost, tty: bool = False) -> list[str]:
        argv = ["ssh"]
        if tty:
            argv.append("-t")
        argv += ["-i", str(self.admin_key_path)]
        if not tty:
            argv += ["-o", "BatchMode=yes"]
        return argv + [f"{host.ssh_user}@{host.hostname}"]

    def install_mcp_key_forced_command(
        self, host: PiHost, mcp_command: str, mcp_user: str
    ) -> InstallResult:
        """Install the MCP_Key as a Forced_Command_Entry in `mcp_user`'s account.

        Logs in with the Admin_Key as the admin user, resolves the MCP user's
        home (getent), then uses sudo on an interactive tty (sudo may prompt)
        to create <home>/.ssh, APPEND the line, and fix owner/modes. The line
        travels base64-encoded inside the quoted command (stdin is the tty).
        Idempotent: skips when the key material is already in the file. The
        key is never written to the admin user's authorized_keys.
        """
        pub = self._pub(self.mcp_key_path)
        line = build_mcp_authorized_line(pub, mcp_command)  # validates input
        if not self.confirm(
            f"Install MCP key for user '{mcp_user}' on {host.alias} "
            f"restricted to command: {mcp_command}?"
        ):
            return InstallResult(False, False, "declined by user")
        home = self._resolve_home(host, mcp_user)
        b64 = base64.b64encode(line.encode()).decode()
        inner = (
            f"set -e; H={shlex.quote(home)}; U={shlex.quote(mcp_user)}; "
            f"M={shlex.quote(key_material(pub))}; "
            f"L=$(printf %s {shlex.quote(b64)} | base64 -d); "
            'F="$H/.ssh/authorized_keys"; '
            'install -d -m 700 -o "$U" "$H/.ssh"; touch "$F"; '
            f'if grep -qF -- "$M" "$F"; then exit {_ALREADY_INSTALLED}; fi; '
            'if [ -s "$F" ] && [ "$(tail -c1 "$F" | wc -l)" -eq 0 ]; then echo >> "$F"; fi; '
            "printf '%s\\n' \"$L\" >> \"$F\"; "
            'chown "$U" "$F" "$H/.ssh"; chmod 600 "$F"; chmod 700 "$H/.ssh"'
        )
        remote = f"sudo sh -c {shlex.quote(inner)}"
        res = self.runner(self._admin_ssh(host, tty=True) + [remote], interactive=True)
        if res.returncode == _ALREADY_INSTALLED:
            return InstallResult(True, False, "MCP key already installed")
        if res.returncode != 0:
            return InstallResult(False, False, f"install failed on {host.alias}")
        return InstallResult(True, True, f"MCP key installed for '{mcp_user}' on {host.alias}")

    def verify_mcp_login(self, entry: MCPServerEntry) -> tuple[bool, str]:
        """Run the exact MCP argv with stdin closed; (ok, first stderr line)."""
        from .mcp_client import build_ssh_argv

        try:
            res = self.runner(build_ssh_argv(entry), input_text="")
        except subprocess.TimeoutExpired:
            return False, "timeout"
        if res.returncode == 0:
            return True, ""
        lines = [ln for ln in res.stderr.splitlines() if ln.strip()]
        return False, lines[0] if lines else f"exit code {res.returncode}"

    def write_ssh_config_entry(self, host: PiHost, key_path: Path | str | None = None) -> bool:
        return write_managed_block(
            self.ssh_dir / "config", host, key_path or self.admin_key_path
        )

    # -- verification / hardening ------------------------------------------
    def verify_access(self, host: PiHost, key_path: Path | str | None = None) -> bool:
        argv = ssh_verify_argv(host, key_path or self.admin_key_path)
        return self.runner(argv).returncode == 0

    def harden_password_auth(self, host: PiHost) -> InstallResult:
        """Disable SSH password auth after a verified key login + confirmation."""
        if not self.verify_access(host):
            return InstallResult(False, False, "key login not verified; refusing to harden")
        if not self.confirm(f"Disable SSH password authentication on {host.alias}?"):
            return InstallResult(False, False, "declined by user")
        conf = "PasswordAuthentication no\n"
        remote = (
            f"sudo sh -c {shlex.quote(f'printf %s {shlex.quote(conf)} > {SSHD_DROPIN} && (systemctl reload ssh || systemctl reload sshd)')}"
        )
        argv = ["ssh", "-t", "-i", str(self.admin_key_path), f"{host.ssh_user}@{host.hostname}", remote]
        res = self.runner(argv, interactive=True)  # sudo may prompt on the tty
        if res.returncode != 0:
            return InstallResult(False, False, f"hardening failed on {host.alias}")
        if not self.verify_access(host):
            return InstallResult(False, True, "hardened, but key login re-check failed")
        return InstallResult(True, True, f"password auth disabled on {host.alias}")

    # -- known hosts --------------------------------------------------------
    def pin_known_hosts(self, host: PiHost, known_hosts_path: Path | str) -> str:
        """Scan the host key, show its fingerprint, write only after confirmation.

        Returns the fingerprint line. Raises RuntimeError on scan failure or
        when the user declines (nothing is written in that case).
        """
        scan = self.runner(["ssh-keyscan", "-t", KEY_TYPE, host.hostname])
        key_lines = [ln for ln in scan.stdout.splitlines() if ln.strip() and not ln.startswith("#")]
        if scan.returncode != 0 or not key_lines:
            raise RuntimeError(f"ssh-keyscan returned no host key for {host.hostname}")
        entry = key_lines[0]
        fp = self.runner(["ssh-keygen", "-lf", "-"], input_text=entry + "\n")
        if fp.returncode != 0 or not fp.stdout.strip():
            raise RuntimeError("could not compute host key fingerprint")
        fingerprint = fp.stdout.strip()
        self.echo(f"Host key for {host.hostname}: {fingerprint}")
        if not self.confirm(f"Pin this host key for {host.alias}?"):
            raise RuntimeError("host key not confirmed; known_hosts not written")
        path = Path(known_hosts_path)
        append_line_idempotent(path, entry)
        path.chmod(0o600)
        return fingerprint

    # -- orchestration ------------------------------------------------------
    def setup_host(self, host: PiHost) -> bool:
        """Admin key flow for one Pi_Host (Req 3.1-3.4, 3.8). Returns verify result."""
        key = self.ensure_admin_key()
        res = self.install_admin_key(host)
        if not res.ok:
            self.echo(res.message)
            return False
        self.write_ssh_config_entry(host, key)
        ok = self.verify_access(host, key)
        self.echo(f"{host.alias}: key login {'OK' if ok else 'FAILED'}")
        return ok

    def setup_mcp(self, host: PiHost, entry: MCPServerEntry) -> InstallResult:
        """MCP key flow (Req 3.9, 3.10, 3.13): install for entry.ssh_user, pin, verify."""
        self.ensure_mcp_key()
        res = self.install_mcp_key_forced_command(host, entry.command, entry.ssh_user)
        if not res.ok:
            return res
        self.pin_known_hosts(host, entry.known_hosts_path)
        ok, reason = self.verify_mcp_login(entry)
        if ok:
            return InstallResult(True, res.changed, f"{res.message}; MCP login verified")
        return InstallResult(False, res.changed, f"{res.message}, but MCP login failed: {reason}")
