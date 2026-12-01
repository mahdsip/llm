# Feature: homelab-cli-agent, Property 36: Secrets never appear on the command line, in output, or in the audit log
"""**Validates: Requirements 12.6**"""
from __future__ import annotations

import io
import os
import subprocess
import tempfile
from pathlib import Path
from unittest import mock

from hypothesis import assume, given, settings, strategies as st
from rich.console import Console

from agent.homelab import deploy, remote_tools, safety
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost
from agent.homelab.private_config import ENV_VAR

_HOST = PiHost("pidata", "pidata.local", "pi", "data", True)
_service = st.from_regex(r"[a-z][a-z0-9]{2,8}", fullmatch=True)
# Secret file content: long enough not to collide with fixed command text.
_secret = st.from_regex(r"[A-Za-z0-9]{14,40}", fullmatch=True)
_extra = st.sampled_from(["", "\n", " tail", "=x"])


@settings(max_examples=100, deadline=None)
@given(service=_service, secret=_secret, extra=_extra, venv=st.booleans())
def test_secret_never_on_command_line_output_or_audit_log(service, secret, extra, venv):
    content = f"{secret}{extra}"
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        local = tmp_path / "service.conf"
        local.write_text(content, encoding="utf-8")
        reqs = tmp_path / "requirements.txt"
        reqs.write_text("pkg==1.0 --hash=sha256:abc\n", encoding="utf-8")
        # The secret must not be derivable from fixed text or paths.
        assume(secret not in str(local) and secret not in service)

        argvs: list[list[str]] = []

        def fake_run(argv, **kwargs):
            argvs.append(list(argv))
            out = "MYAGENT_MISSING\n" if "test -e" in argv[-1] else ""
            return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

        buf = io.StringIO()
        prompts: list[str] = []

        def fake_confirm(text):
            prompts.append(text)
            return True

        steps = deploy.install_service_steps(
            "pidata",
            service,
            f"/usr/local/bin/{service}",
            local_config=str(local),
            remote_config=f"/etc/{service}/{service}.conf",
            python_venv_dir=f"/opt/{service}" if venv else None,
            local_requirements=str(reqs) if venv else None,
        )

        old = os.environ.get(ENV_VAR)
        os.environ[ENV_VAR] = str(tmp_path / "cfg")
        try:
            with mock.patch.object(remote_tools, "_load_inventory", lambda: HostInventory([_HOST])), \
                 mock.patch.object(remote_tools.subprocess, "run", fake_run), \
                 mock.patch.object(deploy, "confirm", fake_confirm), \
                 mock.patch.object(safety, "confirm", fake_confirm), \
                 mock.patch.object(safety, "console", Console(file=buf, force_terminal=False, width=500)):
                result = deploy.deploy_plan("pidata", steps)
            log = tmp_path / "cfg" / safety.AUDIT_LOG_NAME
            audit = log.read_text(encoding="utf-8") if log.exists() else ""
        finally:
            if old is None:
                os.environ.pop(ENV_VAR, None)
            else:
                os.environ[ENV_VAR] = old

        # The secret was handed to scp as a file (never inline).
        assert any(a[0] == "scp" and str(local) in a for a in argvs)
        assert audit, "audit log should have entries"
        for token in {secret, content}:
            for argv in argvs:
                assert all(token not in part for part in argv)
            assert token not in "\n".join(prompts)
            assert token not in buf.getvalue()
            assert token not in result
            assert token not in audit
