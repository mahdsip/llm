# Feature: homelab-cli-agent, Property 37: Smoke-check classification is consistent with the reported service status
"""**Validates: Requirements 12.7**"""
from __future__ import annotations

from unittest import mock

from hypothesis import given, settings, strategies as st

from agent.homelab import deploy

_KNOWN = ["active", "inactive", "activating", "deactivating", "failed", "reloading", "unknown", "not-found"]
_status = st.one_of(
    st.sampled_from(_KNOWN),
    st.text(
        alphabet=st.characters(blacklist_categories=("Cc", "Cs")),
        max_size=20,
    ),
)


def _is_active(status: str) -> bool:
    return status.strip().lower() == "active"


@settings(max_examples=200, deadline=None)
@given(status=_status)
def test_smoke_check_passes_iff_status_is_active(status):
    calls: list[str] = []

    def fake_exec(alias, command):
        calls.append(command)
        if command.startswith("systemctl is-active"):
            # systemctl exits 0 only for an active unit.
            code = 0 if _is_active(status) else 3
            return f"{status}\n[exit code: {code}]"
        return "-- journal line --\n[exit code: 0]"

    with mock.patch.object(deploy, "remote_exec", fake_exec):
        result = deploy.deploy_smoke_check("pidata", "myservice")
        ok, _ = deploy._smoke_check("pidata", "myservice")

    assert ok == _is_active(status)
    assert result.startswith("Smoke check OK") == _is_active(status)
    assert result.startswith("Smoke check FALLÓ") == (not _is_active(status))
    # Journal excerpt is requested only on failure.
    assert any(c.startswith("journalctl") for c in calls) == (not _is_active(status))
