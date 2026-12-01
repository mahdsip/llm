# Feature: homelab-cli-agent, Property 23: Unreachable servers are isolated without affecting others
"""**Validates: Requirements 5.15**"""
from __future__ import annotations

import logging
from pathlib import Path

from hypothesis import given, settings, strategies as st

from agent.homelab.mcp_client import MCPClientManager, ToolSpec
from agent.homelab.models import MCPServerEntry

_alias = st.from_regex(r"[a-z][a-z0-9-]{0,10}", fullmatch=True)
_tool = st.from_regex(r"[a-z][a-z_]{0,10}", fullmatch=True).filter(
    lambda n: not n.endswith("_confirm_action")
)
_fail_stage = st.sampled_from(["factory", "start", "list_tools"])


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class FakeTransport:
    def __init__(self, tools: list[str], fail_at: str | None) -> None:
        self.tools = tools
        self.fail_at = fail_at

    def start(self) -> None:
        if self.fail_at == "start":
            raise ConnectionError("host key verification failed")

    def list_tools(self) -> list[ToolSpec]:
        if self.fail_at == "list_tools":
            raise OSError("connection refused")
        return [ToolSpec(name=t) for t in self.tools]

    def call_tool(self, name, args, timeout):  # pragma: no cover - unused
        raise NotImplementedError

    def close(self) -> None:
        pass


def _entry(alias: str) -> MCPServerEntry:
    return MCPServerEntry(
        alias=alias,
        hostname=f"{alias}.local",
        ssh_user="mcp",
        mcp_key_path=Path("/nonexistent/key"),
        known_hosts_path=Path("/nonexistent/known_hosts"),
        command="home-mcp",
        timeout_seconds=5,
    )


@st.composite
def _scenarios(draw):
    aliases = draw(st.lists(_alias, min_size=1, max_size=8, unique=True))
    plan = {}
    for a in aliases:
        fail = draw(st.one_of(st.none(), _fail_stage))
        tools = draw(st.lists(_tool, min_size=0, max_size=4, unique=True))
        plan[a] = (fail, tools)
    return plan


@settings(max_examples=100, deadline=None)
@given(plan=_scenarios())
def test_unreachable_servers_are_isolated(plan):
    def factory(entry: MCPServerEntry):
        fail, tools = plan[entry.alias]
        if fail == "factory":
            raise OSError("cannot spawn ssh")
        return FakeTransport(tools, None if fail in (None, "factory") else fail)

    mgr = MCPClientManager([_entry(a) for a in plan], transport_factory=factory)
    handler = _Records()
    lg = logging.getLogger("agent.homelab.mcp_client")
    lg.addHandler(handler)
    try:
        connected = mgr.connect_all()
    finally:
        lg.removeHandler(handler)

    ok = {a for a, (fail, _) in plan.items() if fail is None}
    failed = set(plan) - ok

    assert set(connected) == ok
    listed = mgr.list_tools()
    assert set(listed) == ok
    for a in ok:
        assert [s.name for s in listed[a]] == plan[a][1]

    # Exactly one warning per failed alias, naming it; none for healthy ones.
    named = [r.args[0] for r in handler.records if r.args]
    assert sorted(named) == sorted(failed)
    for r in handler.records:
        assert r.levelno == logging.WARNING
        assert r.args[0] in r.getMessage()
