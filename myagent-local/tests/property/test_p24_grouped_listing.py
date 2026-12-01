# Feature: homelab-cli-agent, Property 24: Tool listing partitions exposed tools by server alias with no loss or duplication
"""**Validates: Requirements 5.16**"""
from __future__ import annotations

from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from agent.homelab.mcp_client import MCPClientManager, ToolSpec
from agent.homelab.models import MCPServerEntry

_tool_names = st.text(alphabet="abcdefghijklmnopqrstuvwxyz_", min_size=1, max_size=10).flatmap(
    lambda s: st.sampled_from([s, s + "_confirm_action"])
)
_aliases = st.text(alphabet="abcdefghij", min_size=1, max_size=4)


class FakeTransport:
    def __init__(self, specs: list[ToolSpec]) -> None:
        self._specs = specs

    def start(self) -> None:
        pass

    def list_tools(self) -> list[ToolSpec]:
        return list(self._specs)

    def call_tool(self, name, args, timeout):  # pragma: no cover
        raise AssertionError("no forwarding expected")

    def close(self) -> None:
        pass


@settings(max_examples=100)
@given(
    servers=st.dictionaries(
        _aliases, st.lists(_tool_names, max_size=8, unique=True), max_size=6
    )
)
def test_list_tools_partitions_exposed_tools_by_alias(servers):
    # Tag each spec with its alias in the description so origin is traceable.
    specs = {
        a: [ToolSpec(name=n, description=f"from:{a}") for n in names]
        for a, names in servers.items()
    }
    entries = [
        MCPServerEntry(a, f"{a}.local", "u", Path("/k"), Path("/kh"), "cmd") for a in specs
    ]
    mgr = MCPClientManager(entries, transport_factory=lambda e: FakeTransport(specs[e.alias]))
    mgr.connect_all()
    grouped = mgr.list_tools()

    # Groups are keyed by alias, one per connected server.
    assert set(grouped) == set(specs)

    expected_all = [s for a in specs for s in specs[a] if not s.name.endswith("_confirm_action")]
    flat = [s for group in grouped.values() for s in group]

    # No loss, no duplication: union equals exposed set, sizes add up (disjoint).
    assert len(flat) == len(expected_all)
    assert sorted(flat, key=lambda s: (s.description, s.name)) == sorted(
        expected_all, key=lambda s: (s.description, s.name)
    )
    # Each group holds only its own alias's tools.
    for alias, group in grouped.items():
        assert all(s.description == f"from:{alias}" for s in group)
