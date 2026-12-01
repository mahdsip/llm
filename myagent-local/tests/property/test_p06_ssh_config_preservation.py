# Feature: homelab-cli-agent, Property 6: Writing an SSH config entry preserves every other entry
"""Validates: Requirements 3.3"""
import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from agent.homelab.models import PiHost
from agent.homelab.ssh_provision import SSHProvisioner, build_ssh_config_block

_word = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789.-", min_size=1, max_size=10)
_option = st.tuples(st.sampled_from(["HostName", "User", "Port", "IdentityFile", "ForwardAgent"]), _word)


@st.composite
def other_block(draw):
    alias = "o" + draw(_word)
    opts = draw(st.lists(_option, max_size=4))
    lines = [f"Host {alias}"] + [f"    {k} {v}" for k, v in opts]
    return "\n".join(lines) + "\n"


def _managed(host, key="/k/old"):
    return build_ssh_config_block(host, key)


@st.composite
def scenario(draw):
    alias = "t" + draw(_word)
    host = PiHost(alias, draw(_word), draw(_word), "general", False)
    others = draw(st.lists(other_block(), max_size=5))
    has_prior = draw(st.booleans())
    pos = draw(st.integers(0, len(others)))
    seps = draw(st.lists(st.sampled_from(["", "\n"]), min_size=len(others) + 1, max_size=len(others) + 1))
    return host, others, has_prior, pos, seps


@settings(max_examples=150, deadline=None)
@given(scenario())
def test_ssh_config_entry_preserves_other_entries(sc):
    host, others, has_prior, pos, seps = sc
    segs = list(others)
    if has_prior:
        segs.insert(pos, _managed(host))
    original = "".join(s + sep for s, sep in zip(segs, seps + [""]))

    with tempfile.TemporaryDirectory() as d:
        ssh_dir = Path(d) / ".ssh"
        ssh_dir.mkdir()
        (ssh_dir / "config").write_text(original)
        prov = SSHProvisioner(ssh_dir=ssh_dir, runner=lambda *a, **k: None, env={})
        prov.write_ssh_config_entry(host, "/k/new")
        result = (ssh_dir / "config").read_text()

    # Exactly one managed block for the alias, with the new content.
    assert result.count(f"# myagent:{host.alias} start") == 1
    assert result.count(f"# myagent:{host.alias} end") == 1
    assert result.count(f"Host {host.alias}\n") == 1
    assert _managed(host, "/k/new") in result

    # Every other block is preserved verbatim and in relative order.
    cursor = 0
    for blk in others:
        idx = result.find(blk, cursor)
        assert idx >= 0, f"block lost or reordered: {blk!r}"
        cursor = idx + len(blk)
    for blk in others:
        assert result.count(blk) >= original.count(blk)
