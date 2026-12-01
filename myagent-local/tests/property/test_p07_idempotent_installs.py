# Feature: homelab-cli-agent, Property 7: Key installation and config-entry writing are idempotent
"""**Validates: Requirements 3.6**"""
import base64
import re
import shlex
import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from agent.homelab.models import PiHost
from agent.homelab.ssh_provision import (
    RunResult,
    SSHProvisioner,
    append_line_idempotent,
    build_admin_authorized_line,
    has_key_material,
)

_alias = st.from_regex(r"[a-z][a-z0-9-]{0,10}", fullmatch=True)
_hosts = st.builds(
    PiHost,
    alias=_alias,
    hostname=st.from_regex(r"[a-z0-9][a-z0-9.-]{0,15}", fullmatch=True),
    ssh_user=st.from_regex(r"[a-z][a-z0-9_]{0,8}", fullmatch=True),
    role=st.sampled_from(["router", "nas", "dns"]),
    deployment_allowed=st.booleans(),
)
_keys = st.builds(
    lambda b, c: f"ssh-ed25519 {base64.b64encode(b).decode()} {c}",
    st.binary(min_size=8, max_size=32),
    st.from_regex(r"[a-z]{1,8}@[a-z]{1,8}", fullmatch=True),
)
_cmds = st.from_regex(r"/usr/bin/[a-z]{1,8}( --[a-z]{1,6})?", fullmatch=True)
_other_lines = st.lists(st.from_regex(r"[A-Za-z#][A-Za-z0-9 ]{0,20}", fullmatch=True), max_size=4)


class FakeRemote:
    """Fake runner emulating a remote authorized_keys file."""

    def __init__(self, existing: str = ""):
        self.text = existing

    def __call__(self, argv, input_text=None, interactive=False):
        if argv[0] == "ssh-copy-id":
            pub = Path(argv[argv.index("-i") + 1]).read_text().strip()
            if not has_key_material(self.text, pub):
                self.text += pub + "\n"
            return RunResult(0)
        if argv[0] == "ssh":
            cmd = argv[-1]
            if cmd.startswith("getent "):
                return RunResult(0, "svc:x:999:999::/var/lib/svc:/bin/sh\n")
            assert "-t" in argv and interactive and input_text is None
            inner = shlex.split(cmd)[3]
            b64 = re.search(r"printf %s (\S+) \| base64 -d", inner).group(1)
            line = base64.b64decode(shlex.split(b64)[0]).decode()
            if has_key_material(self.text, line.split('" ', 1)[1]):
                return RunResult(10)
            self.text += line + "\n"
            return RunResult(0)
        return RunResult(0)


def _prov(tmp, remote):
    return SSHProvisioner(
        ssh_dir=tmp, runner=remote, confirm=lambda _m: True, echo=lambda _m: None, env={}
    )


@settings(max_examples=100, deadline=None)
@given(host=_hosts, other=_hosts, key=_keys, pre=_other_lines)
def test_ssh_config_entry_idempotent(host, other, key, pre):
    with tempfile.TemporaryDirectory() as d:
        p = _prov(Path(d), FakeRemote())
        cfg = Path(d) / "config"
        cfg.write_text("".join(f"{ln}\n" for ln in pre))
        p.write_ssh_config_entry(other)
        p.write_ssh_config_entry(host, Path(d) / "k")
        once = cfg.read_text()
        p.write_ssh_config_entry(host, Path(d) / "k")
        assert cfg.read_text() == once
        assert once.count(f"# myagent:{host.alias} start") == 1


@settings(max_examples=100, deadline=None)
@given(host=_hosts, key=_keys, cmd=_cmds, pre=_other_lines)
def test_mcp_forced_command_install_idempotent(host, key, cmd, pre):
    with tempfile.TemporaryDirectory() as d:
        remote = FakeRemote("".join(f"{ln}\n" for ln in pre))
        p = _prov(Path(d), remote)
        Path(str(p.mcp_key_path) + ".pub").write_text(key + "\n")
        r1 = p.install_mcp_key_forced_command(host, cmd, 'svc')
        once = remote.text
        r2 = p.install_mcp_key_forced_command(host, cmd, 'svc')
        assert r1.ok and r2.ok
        assert remote.text == once
        assert once.count(key.split()[1]) == 1


@settings(max_examples=100, deadline=None)
@given(host=_hosts, key=_keys, pre=_other_lines)
def test_admin_key_install_idempotent(host, key, pre):
    with tempfile.TemporaryDirectory() as d:
        remote = FakeRemote("".join(f"{ln}\n" for ln in pre))
        p = _prov(Path(d), remote)
        Path(str(p.admin_key_path) + ".pub").write_text(key + "\n")
        assert p.install_admin_key(host).ok
        once = remote.text
        assert p.install_admin_key(host).ok
        assert remote.text == once
        assert once.count(key.split()[1]) == 1


@settings(max_examples=100, deadline=None)
@given(key=_keys, pre=_other_lines)
def test_append_line_idempotent_local(key, pre):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "authorized_keys"
        f.write_text("".join(f"{ln}\n" for ln in pre))
        line = build_admin_authorized_line(key)
        append_line_idempotent(f, line)
        once = f.read_text()
        assert append_line_idempotent(f, line) is False
        assert f.read_text() == once
        assert once.splitlines().count(line) == 1
