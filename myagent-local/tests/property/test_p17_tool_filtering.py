# Feature: homelab-cli-agent, Property 17: Exposed tool list excludes every Internal_Confirm_Tool and preserves the rest
"""**Validates: Requirements 5.6**"""
from __future__ import annotations

from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from agent.homelab.mcp_client import MCPClientManager, ToolSpec
from agent.homelab.models import MCPServerEntry

_names = st.one_of(
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz_", min_size=1, max_size=15),
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz_", min_size=1, max_size=10).map(
        lambda s: s + "_confirm_action"
    ),
    st.sampled_from(["_confirm_action", "confirm_action", "ha_confirm_action_x", "x_confirm_actions"]),
)
_specs = st.builds(
    ToolSpec,
    name=_names,
    description=st.text(max_size=20),
    input_schema=st.dictionaries(st.text(max_size=5), st.integers(), max_size=3),
)


class FakeTransport:
    def __init__(self, specs: list[ToolSpec]) -> None:
        self._specs = specs

    def start(self) -> None:
        pass

    def list_tools(self) -> list[ToolSpec]:
        return list(self._specs)

    def call_tool(self, name, args, timeout):  # pragma: no cover - never called
        raise AssertionError("no forwarding expected")

    def close(self) -> None:
        pass


def _entry() -> MCPServerEntry:
    return MCPServerEntry("srv", "h.local", "u", Path("/k"), Path("/kh"), "cmd")


@settings(max_examples=100)
@given(tool_specs=st.lists(_specs, max_size=15))
def test_exposed_tools_exclude_confirm_and_preserve_rest(tool_specs):
    mgr = MCPClientManager([_entry()], transport_factory=lambda e: FakeTransport(tool_specs))
    mgr.connect_all()
    exposed = mgr.list_tools()["srv"]
    expected = [s for s in tool_specs if not s.name.endswith("_confirm_action")]
    assert exposed == expected
    assert all(not s.name.endswith("_confirm_action") for s in exposed)
