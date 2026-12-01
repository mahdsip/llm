# Feature: homelab-cli-agent, Property 34: A deployment plan always confirms once before its first step
"""**Validates: Requirements 12.1**"""
from __future__ import annotations

from unittest import mock

from hypothesis import given, settings, strategies as st

from agent.homelab import deploy
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

_HOST = PiHost("pidata", "pidata.local", "pi", "data", True)
_word = st.from_regex(r"[a-z]{1,10}", fullmatch=True)
_step = st.builds(
    lambda d, c: {"description": f"paso {d}", "command": f"echo {c}"},
    _word,
    _word,
)
_steps = st.lists(_step, min_size=1, max_size=12)


@settings(max_examples=150, deadline=None)
@given(steps=_steps)
def test_plan_confirms_exactly_once_before_first_remote_exec(steps):
    events: list[str] = []

    def fake_confirm(text):
        events.append("confirm")
        return True

    def fake_exec(alias, command):
        events.append("exec")
        return "ok\n[exit code: 0]"

    with mock.patch.object(deploy.remote_tools, "_load_inventory", lambda: HostInventory([_HOST])), \
         mock.patch.object(deploy, "remote_exec", fake_exec), \
         mock.patch.object(deploy, "confirm", fake_confirm):
        deploy.deploy_plan("pidata", steps)

    assert events.count("confirm") == 1
    assert events[0] == "confirm"
    assert events.count("exec") == len(steps)
