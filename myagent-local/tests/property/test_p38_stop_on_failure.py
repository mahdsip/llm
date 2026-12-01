# Feature: homelab-cli-agent, Property 38: A failed smoke check stops further changes
"""**Validates: Requirements 12.8**"""
from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from agent.homelab import deploy
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

HOST = PiHost("pidata", "pidata.local", "pi", "data", True)

BAD_STATUS = st.sampled_from(["inactive", "failed", "activating", "deactivating", "unknown", ""])
SERVICE = st.from_regex(r"[a-z][a-z0-9_-]{0,12}", fullmatch=True)


class Fake:
    def __init__(self, status="active", fail_idx=None):
        self.calls: list[str] = []
        self.status, self.fail_idx = status, fail_idx

    def exec(self, alias, command):
        self.calls.append(command)
        if command.startswith("systemctl is-active"):
            return f"{self.status}\n[exit code: {0 if self.status == 'active' else 3}]"
        if command.startswith("journalctl"):
            return "log line\n[exit code: 0]"
        if self.fail_idx is not None and command == f"step{self.fail_idx}":
            return "boom\n[exit code: 1]"
        return "[exit code: 0]"

    def transfer(self, alias, local, remote, direction):
        self.calls.append(f"scp:{remote}")
        return "[exit code: 0]"


def _install(mp, fake):
    monkeypatch = mp
    monkeypatch.setattr(deploy.remote_tools, "_load_inventory", lambda: HostInventory([HOST]))
    monkeypatch.setattr(deploy, "remote_exec", fake.exec)
    monkeypatch.setattr(deploy, "remote_file_transfer", fake.transfer)
    monkeypatch.setattr(deploy, "confirm", lambda text: True)


def _steps(n):
    return [{"description": f"d{i}", "command": f"step{i}"} for i in range(n)]


@settings(max_examples=100, deadline=None)
@given(n=st.integers(1, 6), svc=SERVICE, status=BAD_STATUS)
def test_failed_smoke_check_issues_no_further_calls(n, svc, status):
    fake = Fake(status=status)
    with pytest.MonkeyPatch.context() as mp:
        _install(mp, fake)
        out = deploy.deploy_plan("pidata", _steps(n), svc)
    assert "FALLÓ" in out
    first = next(i for i, c in enumerate(fake.calls) if c.startswith("systemctl is-active"))
    # Only the diagnostic journal read may follow the failing check, and nothing after it.
    assert [c.split()[0] for c in fake.calls[first:]] == ["systemctl", "journalctl"]
    assert fake.calls[:first] == [f"step{i}" for i in range(n)]


@settings(max_examples=100, deadline=None)
@given(n=st.integers(1, 6), data=st.data(), svc=SERVICE)
def test_failed_step_stops_plan_and_skips_smoke_check(n, data, svc):
    k = data.draw(st.integers(0, n - 1))
    fake = Fake(fail_idx=k)
    with pytest.MonkeyPatch.context() as mp:
        _install(mp, fake)
        out = deploy.deploy_plan("pidata", _steps(n), svc)
    assert fake.calls == [f"step{i}" for i in range(k + 1)]
    assert "FALLÓ" in out


@settings(max_examples=100, deadline=None)
@given(svc=SERVICE, status=BAD_STATUS)
def test_standalone_failed_smoke_check_only_reads_journal(svc, status):
    fake = Fake(status=status)
    with pytest.MonkeyPatch.context() as mp:
        _install(mp, fake)
        out = deploy.deploy_smoke_check("pidata", svc)
    assert "FALLÓ" in out
    assert [c.split()[0] for c in fake.calls] == ["systemctl", "journalctl"]
