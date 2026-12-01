# Feature: homelab-cli-agent, Property 35: An existing target file always triggers an extra overwrite confirmation
"""**Validates: Requirements 12.3**"""
from __future__ import annotations

import shlex

from hypothesis import given, settings, strategies as st

from agent.homelab import deploy
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

HOST = PiHost("pidata", "pidata.local", "pi", "data", True)

# Each step: (writes a file?, target exists remotely?)
step_flags = st.lists(st.tuples(st.booleans(), st.booleans()), min_size=1, max_size=8)


@settings(max_examples=100, deadline=None)
@given(flags=step_flags)
def test_existing_target_triggers_extra_confirmation(flags):
    existing = {f"/srv/app/f{i}.conf" for i, (w, e) in enumerate(flags) if w and e}
    confirms: list[str] = []
    cmds: list[str] = []

    def fake_exec(alias, command):
        cmds.append(command)
        if command.startswith("test -e"):
            path = shlex.split(command.split("&&")[0])[2]
            return ("MYAGENT_EXISTS" if path in existing else "MYAGENT_MISSING") + "\n[exit code: 0]"
        return "[exit code: 0]"

    def fake_confirm(text):
        confirms.append(text)
        return True

    steps = []
    for i, (writes, _) in enumerate(flags):
        step = {"description": f"step{i}", "command": f"echo step{i}"}
        if writes:
            step["target_path"] = f"/srv/app/f{i}.conf"
        steps.append(step)

    mp = __import__("pytest").MonkeyPatch()
    try:
        mp.setattr(deploy.remote_tools, "_load_inventory", lambda: HostInventory([HOST]))
        mp.setattr(deploy, "remote_exec", fake_exec)
        mp.setattr(deploy, "confirm", fake_confirm)
        deploy.deploy_plan("pidata", steps)
    finally:
        mp.undo()

    # One plan-level confirmation plus exactly one per existing target.
    assert len(confirms) == 1 + len(existing)
    overwrite = confirms[1:]
    for path in existing:
        assert sum(path in c for c in overwrite) == 1
    # Non-existing targets never produce an extra confirmation.
    for i, (writes, exists) in enumerate(flags):
        if writes and not exists:
            assert not any(f"/srv/app/f{i}.conf" in c for c in confirms)
