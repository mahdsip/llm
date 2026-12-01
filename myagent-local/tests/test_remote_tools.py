"""Unit tests for remote_tools with a faked subprocess (never touches real hosts)."""
from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from agent.homelab import remote_tools as rt
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

HOST = PiHost("pidata", "pidata.local", "pi", "data", True)


@pytest.fixture
def env(private_dir, monkeypatch):
    monkeypatch.setattr(rt, "_load_inventory", lambda: HostInventory([HOST]))
    monkeypatch.setattr(rt.safety, "set_safe_mode", rt.safety.set_safe_mode)
    monkeypatch.setattr(rt.safety, "_safe_mode", False)
    calls = []

    def fake_run(argv, **kw):
        calls.append((argv, kw))
        return SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    monkeypatch.setattr(rt.subprocess, "run", fake_run)
    return calls


def _call(fn, *a):
    return fn(*a)


def test_ssh_argv_has_key_batchmode_timeout():
    argv = rt.build_ssh_argv(HOST, "uptime", "/k")
    assert argv[:3] == ["ssh", "-i", "/k"]
    assert argv.count("BatchMode=yes") == 1
    assert "ConnectTimeout=15" in argv
    assert argv[-2:] == ["pi@pidata.local", "uptime"]


def test_scp_argv_directions():
    up = rt.build_scp_argv(HOST, "a.txt", "/tmp/a", "upload", "/k")
    assert up[-2:] == ["a.txt", "pi@pidata.local:/tmp/a"]
    down = rt.build_scp_argv(HOST, "a.txt", "/tmp/a", "download", "/k")
    assert down[-2:] == ["pi@pidata.local:/tmp/a", "a.txt"]
    with pytest.raises(ValueError):
        rt.build_scp_argv(HOST, "a", "b", "sideways", "/k")


def test_remote_exec_success_prints_and_audits(env, capsys, private_dir):
    out = _call(rt.remote_exec, "pidata", "uptime")
    assert "ok" in out and "[exit code: 0]" in out
    assert env[0][1]["timeout"] == 120
    assert "pidata: uptime" in capsys.readouterr().out
    log = (private_dir / "audit.log").read_text()
    assert "pidata\tuptime\t0" in log


def test_unknown_alias_lists_sorted(env):
    out = _call(rt.remote_exec, "nope", "ls")
    assert out.startswith("[Error]") and "['pidata']" in out
    assert env == []


def test_connect_failure(env, monkeypatch):
    monkeypatch.setattr(
        rt.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=255, stdout="", stderr="timed out"),
    )
    out = _call(rt.remote_exec, "pidata", "ls")
    assert out.startswith("[Error]") and "timed out" in out


def test_run_timeout(env, monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired("ssh", 120)

    monkeypatch.setattr(rt.subprocess, "run", boom)
    out = _call(rt.remote_exec, "pidata", "sleep 999")
    assert out.startswith("[Error]") and "120" in out


def test_unexpected_exception_returns_error(env, monkeypatch):
    def boom(*a, **k):
        raise OSError("ssh missing")

    monkeypatch.setattr(rt.subprocess, "run", boom)
    assert _call(rt.remote_exec, "pidata", "ls") == "[Error] ssh missing"


def test_rejection_skips_subprocess(env, monkeypatch):
    monkeypatch.setattr(rt.safety, "confirm", lambda p: False)
    out = _call(rt.remote_exec, "pidata", "rm -rf /tmp/x")
    assert out == rt.safety.REJECTION_MESSAGE
    assert env == []


def test_output_is_redacted(env, monkeypatch):
    monkeypatch.setattr(
        rt.subprocess, "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout="password=hunter2", stderr=""),
    )
    assert "hunter2" not in _call(rt.remote_exec, "pidata", "env")


def test_file_transfer_upload(env):
    out = _call(rt.remote_file_transfer, "pidata", "a.txt", "/tmp/a", "upload")
    assert "[exit code: 0]" in out
    assert env[0][0][0] == "scp"


def test_file_transfer_bad_direction(env):
    out = _call(rt.remote_file_transfer, "pidata", "a", "b", "x")
    assert out.startswith("[Error]") and env == []
