"""Tests for pure SSH provisioning helpers (Requirements 3.3, 3.6, 3.10, 3.11)."""
from hypothesis import given, strategies as st

from agent.homelab import ssh_provision as sp
from agent.homelab.models import PiHost

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIabc myagent"


def _host(alias="pi1"):
    return PiHost(alias, f"{alias}.local", "pi", "general", False)


def test_config_block_replaces_and_preserves_others(tmp_path):
    cfg = tmp_path / "config"
    cfg.write_text("Host other\n    HostName x\n")
    assert sp.write_managed_block(cfg, _host(), "/k") is True
    once = cfg.read_text()
    assert sp.write_managed_block(cfg, _host(), "/k") is False
    assert cfg.read_text() == once
    sp.write_managed_block(cfg, _host(), "/k2")
    text = cfg.read_text()
    assert text.count("# myagent:pi1 start") == 1
    assert "/k2" in text and "/k\n" not in text
    assert text.startswith("Host other\n    HostName x\n")


def test_append_idempotent(tmp_path):
    p = tmp_path / "ak"
    assert sp.append_line_idempotent(p, KEY)
    assert not sp.append_line_idempotent(p, KEY)
    assert p.read_text() == KEY + "\n"
    assert oct(p.stat().st_mode & 0o777) == "0o600"


def test_lines_and_argv():
    mcp = sp.build_mcp_authorized_line(KEY, "/usr/bin/familia-mcp")
    assert mcp == f'restrict,command="/usr/bin/familia-mcp" {KEY}'
    assert sp.build_admin_authorized_line(KEY) == KEY
    assert sp.has_key_material(mcp, KEY)
    assert sp.ssh_keygen_argv("/k")[:4] == ["ssh-keygen", "-t", "ed25519", "-f"]
    assert sp.ssh_copy_id_argv(_host(), "/k.pub")[-1] == "pi@pi1.local"
    v = sp.ssh_verify_argv(_host(), "/k")
    assert "BatchMode=yes" in v and "PasswordAuthentication=no" in v


cmd_st = st.text(alphabet=st.characters(blacklist_categories=("Cs", "Cc"), blacklist_characters='"\\'), min_size=1)


@given(cmd=cmd_st)
def test_forced_command_prefix(cmd):
    """**Validates: Requirements 3.10, 3.11**"""
    assert sp.build_mcp_authorized_line(KEY, cmd).startswith('restrict,command="' + cmd)
    assert 'restrict,command="' not in sp.build_admin_authorized_line(KEY)


@given(
    pre=st.lists(st.sampled_from(["Host a\n    HostName a\n", "Host b\n    User b\n"]), max_size=3),
    alias=st.sampled_from(["pi1", "a"]),
)
def test_block_idempotent_and_single(pre, alias):
    """**Validates: Requirements 3.3, 3.6**"""
    text = "\n".join(pre)
    block = sp.build_ssh_config_block(_host(alias), "/k")
    once = sp.upsert_managed_block(text, alias, block)
    assert sp.upsert_managed_block(once, alias, block) == once
    assert once.count(f"# myagent:{alias} start") == 1
    for b in pre:
        assert b in once


# --- SSHProvisioner flows (fake runner; never spawns ssh) ---------------------

import pytest


class FakeRunner:
    def __init__(self, tmp, responses=None):
        self.calls = []
        self.responses = responses or {}
        self.tmp = tmp

    def __call__(self, argv, input_text=None, interactive=False):
        self.calls.append((list(argv), input_text, interactive))
        if argv[0] == "ssh-keygen" and "-f" in argv and "-t" in argv:
            p = __import__("pathlib").Path(argv[argv.index("-f") + 1])
            p.write_text("PRIVATE")
            __import__("pathlib").Path(str(p) + ".pub").write_text(KEY + "\n")
            p.chmod(0o644)
        for prefix, res in self.responses.items():
            if argv[0] == prefix or " ".join(argv).startswith(prefix):
                return res(argv) if callable(res) else res
        return sp.RunResult(0, "")


def _prov(tmp_path, runner=None, confirm=True, env=None):
    runner = runner or FakeRunner(tmp_path)
    p = sp.SSHProvisioner(tmp_path / ".ssh", runner, lambda m: confirm, lambda m: None, env or {})
    return p, runner


def test_keys_distinct_mode_600_and_agent(tmp_path):
    p, r = _prov(tmp_path, env={"SSH_AUTH_SOCK": "/x"})
    a, m = p.ensure_admin_key(), p.ensure_mcp_key()
    assert a != m
    assert oct(a.stat().st_mode & 0o777) == "0o600"
    assert oct(m.stat().st_mode & 0o777) == "0o600"
    assert any(c[0][0] == "ssh-add" for c in r.calls)
    n = len(r.calls)
    p.ensure_mcp_key()  # existing key: no regeneration
    assert len(r.calls) == n


def test_no_agent_without_sock(tmp_path):
    p, r = _prov(tmp_path)
    p.ensure_admin_key()
    assert not any(c[0][0] == "ssh-add" for c in r.calls)


def test_install_admin_key_interactive_no_password_arg(tmp_path):
    p, r = _prov(tmp_path)
    p.ensure_admin_key()
    res = p.install_admin_key(_host())
    assert res.ok
    argv, inp, interactive = r.calls[-1]
    assert argv[0] == "ssh-copy-id" and interactive and inp is None


def test_verify_access_flags(tmp_path):
    p, r = _prov(tmp_path)
    assert p.verify_access(_host())
    argv = r.calls[-1][0]
    assert "BatchMode=yes" in argv and "PasswordAuthentication=no" in argv


def _getent(argv):
    return sp.RunResult(0, "svc:x:999:999::/var/lib/svc:/bin/sh\n") if argv[-1].startswith("getent") else sp.RunResult(0)


def test_mcp_forced_command_install_and_idempotent(tmp_path):
    r = FakeRunner(tmp_path, {"ssh": _getent})
    p, _ = _prov(tmp_path, r)
    p.ensure_mcp_key()
    res = p.install_mcp_key_forced_command(_host(), "familia-mcp", "svc")
    assert res.ok and res.changed
    argv, inp, interactive = r.calls[-1]
    assert interactive and inp is None and "-t" in argv
    remote = argv[-1]
    assert remote.startswith("sudo sh -c ")
    assert "/var/lib/svc" in remote and "~/.ssh" not in remote
    r.responses = {"ssh": lambda a: sp.RunResult(10) if "-t" in a else _getent(a)}
    res2 = p.install_mcp_key_forced_command(_host(), "familia-mcp", "svc")
    assert res2.ok and not res2.changed


def test_mcp_install_unknown_user_raises(tmp_path):
    r = FakeRunner(tmp_path, {"ssh -i": sp.RunResult(2)})
    p, _ = _prov(tmp_path, r)
    p.ensure_mcp_key()
    with pytest.raises(RuntimeError):
        p.install_mcp_key_forced_command(_host(), "x", "svc")
    with pytest.raises(RuntimeError):
        p.install_mcp_key_forced_command(_host(), "x", "bad user;rm")


def test_mcp_install_declined(tmp_path):
    p, r = _prov(tmp_path, confirm=False)
    p.ensure_mcp_key()
    n = len(r.calls)
    assert not p.install_mcp_key_forced_command(_host(), "x", "svc").ok
    assert len(r.calls) == n


def test_harden_requires_verify_and_confirm(tmp_path):
    r = FakeRunner(tmp_path, {"ssh -i": sp.RunResult(255)})
    p, _ = _prov(tmp_path, r)
    assert not p.harden_password_auth(_host()).ok
    assert not any("sshd" in " ".join(c[0]) for c in r.calls)
    p2, r2 = _prov(tmp_path, confirm=False)
    assert not p2.harden_password_auth(_host()).ok
    assert not any("sshd" in " ".join(c[0]) for c in r2.calls)
    p3, r3 = _prov(tmp_path)
    assert p3.harden_password_auth(_host()).ok
    assert any("PasswordAuthentication no" in " ".join(c[0]) for c in r3.calls)


def test_pin_known_hosts(tmp_path):
    entry = "pi1.local ssh-ed25519 AAAAhost"
    r = FakeRunner(tmp_path, {
        "ssh-keyscan": sp.RunResult(0, "# c\n" + entry + "\n"),
        "ssh-keygen -lf": sp.RunResult(0, "256 SHA256:abc pi1.local (ED25519)\n"),
    })
    kh = tmp_path / "known_hosts.pi1"
    p, _ = _prov(tmp_path, r, confirm=False)
    with pytest.raises(RuntimeError):
        p.pin_known_hosts(_host(), kh)
    assert not kh.exists()
    p, _ = _prov(tmp_path, r)
    assert "SHA256:abc" in p.pin_known_hosts(_host(), kh)
    p.pin_known_hosts(_host(), kh)
    assert kh.read_text() == entry + "\n"
