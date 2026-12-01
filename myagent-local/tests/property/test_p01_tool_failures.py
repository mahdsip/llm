# Feature: homelab-cli-agent, Property 1: Tool failures never raise, always return an error string
"""**Validates: Requirements 1.5**"""
from __future__ import annotations

import os
import subprocess
import tempfile
from unittest import mock

from hypothesis import given, settings, strategies as st

from agent.homelab import remote_tools as rt
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

HOST = PiHost("pidata", "pidata.local", "pi", "data", True)

_msg = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=40)
_exceptions = st.one_of(
    _msg.map(OSError),
    _msg.map(RuntimeError),
    _msg.map(ValueError),
    _msg.map(PermissionError),
    _msg.map(FileNotFoundError),
    st.just(subprocess.TimeoutExpired("ssh", 120)),
    st.just(subprocess.SubprocessError("boom")),
    st.just(KeyError("x")),
)
# Where the failure is injected.
_stages = st.sampled_from(["subprocess", "inventory", "confirm"])
_directions = st.sampled_from(["upload", "download", "sideways"])
_text = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=30)


def _raiser(exc):
    def _raise(*a, **k):
        raise exc

    return _raise


def _run_with_failure(stage, exc, call):
    with tempfile.TemporaryDirectory() as tmp:
        env = {"MYAGENT_HOMELAB_DIR": os.path.join(tmp, "cfg"), "HOME": tmp}
        os.makedirs(env["MYAGENT_HOMELAB_DIR"], mode=0o700)
        inv = HostInventory([HOST])
        patches = [
            mock.patch.dict(os.environ, env),
            mock.patch.object(rt, "_load_inventory", lambda: inv),
            mock.patch.object(rt.safety, "_safe_mode", True),
            mock.patch.object(rt.safety, "confirm", lambda prompt: True),
            mock.patch.object(
                rt.subprocess,
                "run",
                lambda *a, **k: mock.Mock(returncode=0, stdout="ok", stderr=""),
            ),
        ]
        if stage == "subprocess":
            patches.append(mock.patch.object(rt.subprocess, "run", _raiser(exc)))
        elif stage == "inventory":
            patches.append(mock.patch.object(rt, "_load_inventory", _raiser(exc)))
        else:
            patches.append(mock.patch.object(rt.safety, "confirm", _raiser(exc)))
        for p in patches:
            p.start()
        try:
            return call()
        finally:
            for p in reversed(patches):
                p.stop()


@settings(max_examples=150, deadline=None)
@given(stage=_stages, exc=_exceptions, command=_text)
def test_remote_exec_never_raises(stage, exc, command):
    result = _run_with_failure(stage, exc, lambda: rt.remote_exec("pidata", command))
    assert isinstance(result, str)
    assert result.startswith("[Error]")


@settings(max_examples=150, deadline=None)
@given(stage=_stages, exc=_exceptions, local=_text, remote=_text, direction=_directions)
def test_remote_file_transfer_never_raises(stage, exc, local, remote, direction):
    result = _run_with_failure(
        stage, exc, lambda: rt.remote_file_transfer("pidata", local, remote, direction)
    )
    assert isinstance(result, str)
    assert result.startswith("[Error]")


@settings(max_examples=100, deadline=None)
@given(exc=_exceptions, command=_text)
def test_audit_failure_does_not_crash(exc, command):
    def call():
        with mock.patch.object(rt.safety, "append_audit_log", _raiser(exc)):
            return rt.remote_exec("pidata", command)

    result = _run_with_failure("none", exc, call)
    assert isinstance(result, str)
