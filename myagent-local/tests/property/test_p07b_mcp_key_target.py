# Feature: homelab-cli-agent, Property 7 (supplement): MCP key lands only in the MCP user's file, via sudo
"""**Validates: Requirements 3.6, 3.9, 3.10, 3.11, 5.1, 5.2**

Fake remote with two authorized_keys files (admin home and MCP user home).
No real ssh is run and no real ~/.ssh is touched.
"""
import base64
import re
import shlex
import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from agent.homelab.models import PiHost
from agent.homelab.ssh_provision import RunResult, SSHProvisioner

ADMIN_HOME = "/home/admin"
MCP_HOME = "/var/lib/svc"
PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMCPKEYMATERIAL myagent-mcp"
HOST = PiHost("pi1", "pi1.local", "admin", "general", False)

_line = st.one_of(
    st.from_regex(r"#[A-Za-z0-9 ]{0,20}", fullmatch=True),
    st.from_regex(r"ssh-ed25519 AAAA[A-Za-z0-9]{8,20} [a-z]{1,8}", fullmatch=True),
    st.from_regex(r'restrict,command="/usr/bin/[a-z]{1,8}" ssh-ed25519 AAAA[A-Za-z0-9]{8,20} proxy', fullmatch=True),
)
_files = st.tuples(st.lists(_line, max_size=5), st.booleans()).map(
    lambda t: "\n".join(t[0]) + ("\n" if t[1] and t[0] else "")
)


class TwoFileRemote:
    def __init__(self, mcp_text: str, admin_text: str):
        self.files = {MCP_HOME: mcp_text, ADMIN_HOME: admin_text}
        self.ssh_commands: list[tuple[list[str], str]] = []

    def __call__(self, argv, input_text=None, interactive=False):
        if argv[0] != "ssh":
            return RunResult(0)
        cmd = argv[-1]
        self.ssh_commands.append((list(argv), cmd))
        if cmd.startswith("getent "):
            return RunResult(0, f"svc:x:999:999::{MCP_HOME}:/bin/sh\n")
        assert cmd.startswith("sudo sh -c ")
        inner = shlex.split(cmd)[3]
        home = shlex.split(re.search(r"H=(\S+);", inner).group(1))[0]
        b64 = shlex.split(re.search(r"printf %s (\S+) \| base64 -d", inner).group(1))[0]
        line = base64.b64decode(b64).decode()
        text = self.files[home]
        material = " ".join(line.split('" ', 1)[1].split()[:2])
        if material in text:
            return RunResult(10)
        if text and not text.endswith("\n"):
            text += "\n"
        self.files[home] = text + line + "\n"
        return RunResult(0)


def _install(remote: TwoFileRemote):
    with tempfile.TemporaryDirectory() as d:
        p = SSHProvisioner(Path(d), remote, lambda _m: True, lambda _m: None, {})
        Path(str(p.mcp_key_path) + ".pub").write_text(PUB + "\n")
        return p.install_mcp_key_forced_command(HOST, "/opt/familia-mcp/bin/familia-mcp", "svc")


@settings(max_examples=100, deadline=None)
@given(mcp_text=_files, admin_text=_files)
def test_install_preserves_lines_appends_one_forced_line_and_spares_admin(mcp_text, admin_text):
    remote = TwoFileRemote(mcp_text, admin_text)
    res = _install(remote)
    assert res.ok and res.changed
    old = mcp_text.splitlines()
    new = remote.files[MCP_HOME].splitlines()
    assert new[: len(old)] == old  # every existing line kept, in order
    added = new[len(old):]
    assert len(added) == 1
    assert added[0].startswith('restrict,command="/opt/familia-mcp/bin/familia-mcp" ') and PUB in added[0]
    assert remote.files[ADMIN_HOME] == admin_text  # admin file untouched
    # second install is a no-op
    before = dict(remote.files)
    res2 = _install(remote)
    assert res2.ok and not res2.changed and remote.files == before


@settings(max_examples=50, deadline=None)
@given(mcp_text=_files)
def test_every_remote_command_on_mcp_home_uses_sudo(mcp_text):
    remote = TwoFileRemote(mcp_text, "")
    _install(remote)
    for argv, cmd in remote.ssh_commands:
        if cmd.startswith("getent "):
            continue  # reads the passwd database only, never the MCP user's file
        assert cmd.startswith("sudo sh -c ")
        assert MCP_HOME in cmd and ADMIN_HOME not in cmd
        assert "~" not in cmd
