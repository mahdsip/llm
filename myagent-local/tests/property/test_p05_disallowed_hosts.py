# Feature: homelab-cli-agent, Property 5: Deployment is refused for hosts not allowed to deploy
"""**Validates: Requirements 2.10**"""
from __future__ import annotations

from unittest import mock

from hypothesis import given, settings, strategies as st

from agent.homelab import deploy
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

_alias = st.from_regex(r"[a-z]([a-z0-9-]{0,8}[a-z0-9])?", fullmatch=True)
_cmd = st.text(min_size=1, max_size=20).filter(lambda s: s.strip())


@st.composite
def scenario(draw):
    aliases = draw(st.lists(_alias, min_size=1, max_size=6, unique=True))
    flags = [draw(st.booleans()) for _ in aliases]
    if all(flags):
        flags[0] = False
    hosts = [
        PiHost(a, f"{a}.local", "pi", f"role{i}", f)
        for i, (a, f) in enumerate(zip(aliases, flags))
    ]
    denied = draw(st.sampled_from([h for h in hosts if not h.deployment_allowed]))
    cmds = draw(st.lists(_cmd, min_size=1, max_size=4))
    return hosts, denied, [{"description": f"s{i}", "command": c} for i, c in enumerate(cmds)]


@settings(max_examples=100, deadline=None)
@given(data=scenario(), answer=st.booleans())
def test_deploy_refused_for_disallowed_host(data, answer):
    hosts, denied, steps = data
    inv = HostInventory(hosts)
    execs, transfers, confirms = [], [], []

    def fake_exec(alias, command):
        execs.append((alias, command))
        return "[exit code: 0]"

    def fake_transfer(*a):
        transfers.append(a)
        return "[exit code: 0]"

    def fake_confirm(text):
        confirms.append(text)
        return answer

    with mock.patch.object(deploy.remote_tools, "_load_inventory", lambda: inv), \
            mock.patch.object(deploy, "remote_exec", fake_exec), \
            mock.patch.object(deploy, "remote_file_transfer", fake_transfer), \
            mock.patch.object(deploy, "confirm", fake_confirm):
        out = deploy.deploy_plan(denied.alias, steps)

    assert "deployment_allowed" in out
    assert execs == [] and transfers == [] and confirms == []
