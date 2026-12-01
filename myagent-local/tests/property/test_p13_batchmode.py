# Feature: homelab-cli-agent, Property 13: Remote execution always disables password prompts
"""**Validates: Requirements 4.6**"""
from __future__ import annotations
from hypothesis import given, settings, strategies as st
from agent.homelab.models import PiHost
from agent.homelab.remote_tools import build_scp_argv, build_ssh_argv
_word = st.from_regex(r"[a-z][a-z0-9_]{0,11}", fullmatch=True)
pi_hosts = st.builds(
    PiHost,
    alias=_word,
    hostname=_word.map(lambda s: f"{s}.local"),
    ssh_user=_word,
    role=_word,
    deployment_allowed=st.booleans(),
)
commands = st.one_of(
    st.text(max_size=80),
    st.sampled_from(["BatchMode=yes", "-o BatchMode=yes", "BatchMode=no", "ls -la"]),
)
paths = st.text(min_size=1, max_size=40)
keys = st.from_regex(r"/tmp/[a-z0-9_]{1,12}", fullmatch=True)


def _batchmode_options(argv: list[str]) -> int:
    return sum(
        1 for i in range(len(argv) - 1) if argv[i] == "-o" and argv[i + 1] == "BatchMode=yes"
    )


@settings(max_examples=200, deadline=None)
@given(host=pi_hosts, command=commands, key=keys)
def test_ssh_argv_has_batchmode_exactly_once(host, command, key):
    argv = build_ssh_argv(host, command, key)
    assert argv[-1] == command
    # Inspect options only (the free-form command is the last element).
    assert _batchmode_options(argv[:-1]) == 1
    assert argv[:-1].count("BatchMode=yes") == 1
    assert not any(a.startswith("BatchMode=") and a != "BatchMode=yes" for a in argv[:-1])


@settings(max_examples=100, deadline=None)
@given(
    host=pi_hosts,
    local=paths,
    remote=paths,
    direction=st.sampled_from(["upload", "download"]),
    key=keys,
)
def test_scp_argv_has_batchmode_exactly_once(host, local, remote, direction, key):
    argv = build_scp_argv(host, local, remote, direction, key)
    options = argv[: argv.index("--")]
    assert _batchmode_options(options) == 1
    assert options.count("BatchMode=yes") == 1
