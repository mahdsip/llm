# Feature: homelab-cli-agent, Property 14: Remote execution always displays target and command before running
"""**Validates: Requirements 4.7**"""
from __future__ import annotations

import io
from types import SimpleNamespace
from unittest import mock

from hypothesis import given, settings, strategies as st
from rich.console import Console

from agent.homelab import remote_tools as rt
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

_alias = st.from_regex(r"[a-z][a-z0-9]{0,19}", fullmatch=True)
_command = st.text(
    alphabet=st.characters(blacklist_categories=("Cc", "Cs", "Zs", "Zl", "Zp")) | st.just(" "),
    min_size=1,
    max_size=60,
).filter(lambda s: s.strip() != "")


@settings(max_examples=150, deadline=None)
@given(alias=_alias, command=_command)
def test_target_and_command_displayed_before_subprocess(alias, command):
    host = PiHost(alias, f"{alias}.local", "pi", "data", True)
    buf = io.StringIO()
    console = Console(file=buf, width=10_000, force_terminal=False, color_system=None)
    shown_before_run: list[str] = []

    def fake_run(argv, **kw):
        shown_before_run.append(buf.getvalue())
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")

    with mock.patch.object(rt, "_load_inventory", lambda: HostInventory([host])), \
         mock.patch.object(rt.safety, "console", console), \
         mock.patch.object(rt.safety, "confirm", lambda text: True), \
         mock.patch.object(rt.safety, "append_audit_log", lambda *a, **k: None), \
         mock.patch.object(rt.subprocess, "run", fake_run):
        rt.remote_exec(alias, command)

    assert len(shown_before_run) == 1
    assert alias in shown_before_run[0]
    assert command in shown_before_run[0]
