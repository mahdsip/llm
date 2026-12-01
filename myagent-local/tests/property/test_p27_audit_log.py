# Feature: homelab-cli-agent, Property 27: Every execution appends exactly one matching audit record
"""**Validates: Requirements 6.3**"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from agent.homelab.private_config import ENV_VAR
from agent.homelab.safety import AUDIT_LOG_NAME, append_audit_log

_target = st.from_regex(r"[a-z0-9][a-z0-9-]{0,10}", fullmatch=True)
# Commands free of secret-shaped words so redaction does not alter them.
_command = st.builds(
    lambda base, arg: f"{base} {arg}",
    st.sampled_from(["ls -la", "df -h", "uptime", "systemctl status ssh", "echo hello", "cat /etc/hostname"]),
    st.from_regex(r"[0-9]{0,6}", fullmatch=True),
)
_exit_code = st.one_of(st.none(), st.integers(min_value=-255, max_value=255))
_executions = st.lists(st.tuples(_target, _command, _exit_code), min_size=1, max_size=10)


@settings(max_examples=100, deadline=None)
@given(executions=_executions)
def test_each_execution_appends_exactly_one_matching_record(executions):
    with tempfile.TemporaryDirectory() as tmp:
        old = os.environ.get(ENV_VAR)
        os.environ[ENV_VAR] = str(Path(tmp) / "cfg")
        try:
            log = Path(tmp) / "cfg" / AUDIT_LOG_NAME
            for i, (target, command, code) in enumerate(executions):
                append_audit_log(target, command, code)
                lines = log.read_text(encoding="utf-8").splitlines()
                assert len(lines) == i + 1
                _ts, t, c, e = lines[-1].split("\t")
                assert t == target
                assert c == command
                assert e == ("" if code is None else str(code))
            # Order preserved
            lines = log.read_text(encoding="utf-8").splitlines()
            got = [tuple(l.split("\t")[1:3]) for l in lines]
            assert got == [(t, c) for t, c, _ in executions]
        finally:
            if old is None:
                os.environ.pop(ENV_VAR, None)
            else:
                os.environ[ENV_VAR] = old
