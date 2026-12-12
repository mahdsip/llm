"""Extra unit tests for remote_tools (faked subprocess; never runs real ssh/scp)."""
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
    monkeypatch.setattr(rt.safety, "_safe_mode", False)
    monkeypatch.setenv(rt.ADMIN_KEY_ENV, "/fake/admin_key")
    state = {"calls": [], "result": SimpleNamespace(returncode=0, stdout="ok", stderr="")}

    def fake_run(argv, **kw):
        state["calls"].append((argv, kw))
        res = state["result"]
        if isinstance(res, Exception):
            raise res
        return res

    monkeypatch.setattr(rt.subprocess, "run", fake_run)
    return state


def test_constants():
    assert rt.CONNECT_TIMEOUT == 15
    assert rt.RUN_TIMEOUT == 120


def test_exec_argv_uses_admin_key_and_timeouts(env):
    rt.remote_exec("pidata", "uptime")
    argv, kw = env["calls"][0]
    assert argv[0] == "ssh"
    assert argv[argv.index("-i") + 1] == "/fake/admin_key"
    assert "BatchMode=yes" in argv and "ConnectTimeout=15" in argv
    assert kw["timeout"] == 120
    assert "shell" not in kw or not kw["shell"]


def test_scp_argv_has_batchmode_and_connect_timeout():
    argv = rt.build_scp_argv(HOST, "a", "/b", "upload", "/k")
    assert argv[0] == "scp"
    assert "BatchMode=yes" in argv and "ConnectTimeout=15" in argv
    assert argv[-3] == "--"


def test_exit_255_is_connection_error_with_alias(env):
    env["result"] = SimpleNamespace(returncode=255, stdout="", stderr="Connection refused")
    out = rt.remote_exec("pidata", "ls")
    assert out.startswith("[Error]") and "pidata" in out and "Connection refused" in out


def test_nonzero_exit_is_not_connection_error(env):
    env["result"] = SimpleNamespace(returncode=2, stdout="", stderr="no such file")
    out = rt.remote_exec("pidata", "ls /x")
    assert not out.startswith("[Error]")
    assert "no such file" in out and "[exit code: 2]" in out


def test_stdout_and_stderr_combined(env):
    env["result"] = SimpleNamespace(returncode=0, stdout="out", stderr="err")
    out = rt.remote_exec("pidata", "x")
    assert "out" in out and "err" in out


def test_timeout_is_audited_and_reported(env, private_dir):
    env["result"] = subprocess.TimeoutExpired("ssh", 120)
    out = rt.remote_exec("pidata", "sleep 999")
    assert out.startswith("[Error]") and "120" in out
    assert "pidata\tsleep 999" in (private_dir / "audit.log").read_text()


def test_upload_and_download_via_tool(env):
    up = rt.remote_file_transfer("pidata", "a.txt", "/tmp/a", "upload")
    down = rt.remote_file_transfer("pidata", "b.txt", "/tmp/b", "download")
    assert "[exit code: 0]" in up and "[exit code: 0]" in down
    up_argv, down_argv = env["calls"][0][0], env["calls"][1][0]
    assert up_argv[-2:] == ["a.txt", "pi@pidata.local:/tmp/a"]
    assert down_argv[-2:] == ["pi@pidata.local:/tmp/b", "b.txt"]
    assert env["calls"][0][1]["timeout"] == 120


def test_transfer_timeout(env):
    env["result"] = subprocess.TimeoutExpired("scp", 120)
    out = rt.remote_file_transfer("pidata", "a", "/b", "upload")
    assert out.startswith("[Error]") and "120" in out


def test_transfer_unknown_alias(env):
    out = rt.remote_file_transfer("nope", "a", "/b", "upload")
    assert out.startswith("[Error]") and env["calls"] == []


def test_transfer_rejected_skips_subprocess(env, monkeypatch):
    monkeypatch.setattr(rt.safety, "gate", lambda a, c, **k: "REJECTED")
    assert rt.remote_file_transfer("pidata", "a", "/b", "upload") == "REJECTED"
    assert env["calls"] == []


def test_long_output_truncated(env):
    env["result"] = SimpleNamespace(returncode=0, stdout="x" * 10000, stderr="")
    out = rt.remote_exec("pidata", "cat big")
    assert len(out) < rt.OUTPUT_MAX_CHARS + 100
    assert "truncada" in out
