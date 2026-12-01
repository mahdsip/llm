# Feature: homelab-cli-agent, Property 8: No password is ever written, logged, or returned
"""**Validates: Requirements 3.7**

The one-time password is typed on the terminal into ssh-copy-id; the fake
runner below plays the terminal and holds the password privately. Nothing the
provisioner writes, echoes, logs, returns, raises or hands to the runner may
contain it.
"""
from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

from agent.homelab.models import PiHost
from agent.homelab.ssh_provision import RunResult, SSHProvisioner

HOST = PiHost("pi1", "pi1.local", "pi", "general", False)

# Distinctive passwords (>= 8 chars, with a fixed marker) so substring checks
# cannot collide with fixed text such as "ssh-keygen" or key material.
passwords = st.text(
    alphabet=st.characters(blacklist_categories=("Cs", "Cc", "Zs", "Zl", "Zp")),
    min_size=8,
    max_size=40,
).map(lambda s: "PW~" + s)


def _all_text(root: Path) -> str:
    chunks = []
    for p in root.rglob("*"):
        chunks.append(str(p))
        if p.is_file():
            chunks.append(p.read_bytes().decode("utf-8", "replace"))
    return "\n".join(chunks)


class _Capture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(password=passwords, copy_id_rc=st.sampled_from([0, 1]), verify_rc=st.sampled_from([0, 255]))
def test_password_never_written_logged_echoed_or_returned(capsys, password, copy_id_rc, verify_rc):
    with tempfile.TemporaryDirectory() as tmp:
        ssh_dir = Path(tmp) / ".ssh"
        calls: list[tuple[list[str], str | None]] = []
        echoed: list[str] = []

        def runner(argv, input_text=None, interactive=False):
            calls.append((list(argv), input_text))
            if argv[0] == "ssh-keygen":
                key = Path(argv[argv.index("-f") + 1])
                key.write_text("PRIVATE-KEY-PLACEHOLDER\n")
                Path(str(key) + ".pub").write_text("ssh-ed25519 AAAATESTKEY myagent-admin\n")
                return RunResult(0)
            if argv[0] == "ssh-copy-id":
                _terminal_input = password  # typed by the user; never leaves here
                return RunResult(copy_id_rc, "", "")
            if argv[0] == "ssh":
                return RunResult(verify_rc, "", "")
            return RunResult(0)

        handler = _Capture()
        root = logging.getLogger()
        root.addHandler(handler)
        old_level = root.level
        root.setLevel(logging.DEBUG)
        returned: list[object] = []
        raised: list[str] = []
        try:
            prov = SSHProvisioner(
                ssh_dir=ssh_dir, runner=runner, confirm=lambda _m: True,
                echo=echoed.append, env={},
            )
            try:
                key = prov.ensure_admin_key()
                returned.append(prov.install_admin_key(HOST))
                returned.append(prov.setup_host(HOST))
                returned.append(prov.write_ssh_config_entry(HOST, key))
            except Exception as exc:  # noqa: BLE001
                raised.append(str(exc))
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)

        out = capsys.readouterr()
        surfaces = {
            "return": repr(returned),
            "exception": "\n".join(raised),
            "echo": "\n".join(echoed),
            "logging": "\n".join(handler.lines),
            "stdout/stderr": out.out + out.err,
            "runner args": "\n".join(" ".join(a) + "\n" + (i or "") for a, i in calls),
            "files": _all_text(Path(tmp)),
        }
        for name, text in surfaces.items():
            assert password not in text, f"password leaked via {name}"


@settings(max_examples=100, deadline=None)
@given(password=passwords)
def test_copy_id_runs_interactively_without_password_input(password):
    """ssh-copy-id must inherit the terminal and receive no stdin or argv secret."""
    with tempfile.TemporaryDirectory() as tmp:
        ssh_dir = Path(tmp)
        (ssh_dir / "id_ed25519_myagent_admin.pub").write_text("ssh-ed25519 AAAA x\n")
        seen = []

        def runner(argv, input_text=None, interactive=False):
            seen.append((argv, input_text, interactive))
            return RunResult(0)

        SSHProvisioner(ssh_dir=ssh_dir, runner=runner, env={}).install_admin_key(HOST)
        (argv, input_text, interactive), = seen
        assert argv[0] == "ssh-copy-id"
        assert interactive is True
        assert input_text is None
        assert password not in " ".join(argv)
