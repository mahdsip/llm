"""Extra provisioning tests with a fake HOME and fake runner (task 6.9).

Complements test_ssh_provision.py and test_discovery.py. Never spawns ssh.
Covers Requirements 3.1, 3.4, 3.5, 3.9, 3.13, 2.4.
"""
import re
from pathlib import Path

import pytest

from agent.homelab import ssh_provision as sp
from agent.homelab.discovery import (
    DiscoveredHost,
    add_selected_to_inventory,
    scan_ssh_hosts,
    select_hosts,
)
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

PUB = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIextra myagent"
IP_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def _host():
    return PiHost("pi1", "pi1.local", "pi", "general", False)


class Fake:
    """Fake runner: creates key files on ssh-keygen, records every call."""

    def __init__(self, fail=None, keygen_ok=True, verify_results=None):
        self.calls = []
        self.fail = fail or (lambda argv: False)
        self.keygen_ok = keygen_ok
        self.verify_results = list(verify_results or [])

    def __call__(self, argv, input_text=None, interactive=False):
        self.calls.append((list(argv), input_text, interactive))
        if argv[0] == "ssh-keygen" and "-t" in argv:
            if not self.keygen_ok:
                return sp.RunResult(1)
            p = Path(argv[argv.index("-f") + 1])
            p.write_text("PRIVATE")
            Path(str(p) + ".pub").write_text(PUB + "\n")
            p.chmod(0o644)  # permissive on purpose; provisioner must tighten
            return sp.RunResult(0)
        if "PasswordAuthentication=no" in argv and self.verify_results:
            return sp.RunResult(self.verify_results.pop(0))
        if self.fail(argv):
            return sp.RunResult(1)
        return sp.RunResult(0, "")


def _prov(home, runner, confirm=True):
    return sp.SSHProvisioner(home / ".ssh", runner, lambda m: confirm, lambda m: None, {})


def _mode(p):
    return p.stat().st_mode & 0o777


def test_ssh_dir_700_keys_600_and_existing_key_mode_repaired(tmp_path):
    p = _prov(tmp_path, Fake())
    a, m = p.ensure_admin_key(), p.ensure_mcp_key()
    assert _mode(p.ssh_dir) == 0o700
    assert _mode(a) == _mode(m) == 0o600
    a.chmod(0o666)
    p.ensure_admin_key()
    assert _mode(a) == 0o600


def test_admin_and_mcp_key_files_and_pubkeys_differ(tmp_path):
    p = _prov(tmp_path, Fake())
    a, m = p.ensure_admin_key(), p.ensure_mcp_key()
    assert a.name == sp.ADMIN_KEY_NAME and m.name == sp.MCP_KEY_NAME and a != m
    assert Path(str(a) + ".pub").exists() and Path(str(m) + ".pub").exists()


def test_keygen_failure_raises(tmp_path):
    p = _prov(tmp_path, Fake(keygen_ok=False))
    with pytest.raises(RuntimeError):
        p.ensure_admin_key()


def test_keygen_is_interactive_and_has_no_passphrase_arg(tmp_path):
    r = Fake()
    _prov(tmp_path, r).ensure_admin_key()
    argv, inp, interactive = r.calls[0]
    assert interactive and inp is None and "-N" not in argv


def test_setup_host_flow_writes_config_and_verifies(tmp_path):
    r = Fake()
    p = _prov(tmp_path, r)
    assert p.setup_host(_host()) is True
    names = [c[0][0] for c in r.calls]
    assert names.index("ssh-keygen") < names.index("ssh-copy-id") < names.index("ssh")
    cfg = (p.ssh_dir / "config").read_text()
    assert "Host pi1" in cfg and str(p.admin_key_path) in cfg
    assert "IdentitiesOnly yes" in cfg


def test_setup_host_stops_when_copy_id_fails(tmp_path):
    r = Fake(fail=lambda argv: argv[0] == "ssh-copy-id")
    p = _prov(tmp_path, r)
    assert p.setup_host(_host()) is False
    assert not (p.ssh_dir / "config").exists()
    assert not any(c[0][0] == "ssh" for c in r.calls)


def test_setup_host_reports_failed_verification(tmp_path):
    p = _prov(tmp_path, Fake(verify_results=[255]))
    assert p.setup_host(_host()) is False


def test_install_admin_key_requires_existing_pubkey(tmp_path):
    r = Fake()
    res = _prov(tmp_path, r).install_admin_key(_host())
    assert not res.ok and r.calls == []


def test_no_password_reaches_runner(tmp_path):
    r = Fake()
    p = _prov(tmp_path, r)
    p.setup_host(_host())
    for argv, inp, _ in r.calls:
        assert inp is None or "password" not in inp.lower()
        assert not any(a.lower().startswith(("-p", "sshpass")) and a != "-port" for a in argv[:1])
        assert "sshpass" not in argv


def test_harden_verifies_before_any_remote_change_and_rechecks(tmp_path):
    r = Fake()
    p = _prov(tmp_path, r)
    assert p.harden_password_auth(_host()).ok
    kinds = []
    for argv, _, _ in r.calls:
        if "PasswordAuthentication=no" in argv:
            kinds.append("verify")
        elif "PasswordAuthentication no" in " ".join(argv):
            kinds.append("harden")
    assert kinds == ["verify", "harden", "verify"]


def test_harden_unverified_login_makes_no_remote_change_or_prompt(tmp_path):
    asked = []
    r = Fake(verify_results=[255])
    p = sp.SSHProvisioner(tmp_path / ".ssh", r, lambda m: asked.append(m) or True, lambda m: None, {})
    res = p.harden_password_auth(_host())
    assert not res.ok and not res.changed
    assert asked == [] and len(r.calls) == 1


def test_harden_reports_failure_and_recheck_failure(tmp_path):
    p = _prov(tmp_path, Fake(fail=lambda argv: "-t" in argv))
    res = p.harden_password_auth(_host())
    assert not res.ok and not res.changed
    p2 = _prov(tmp_path, Fake(verify_results=[0, 255]))
    res2 = p2.harden_password_auth(_host())
    assert not res2.ok and res2.changed


def _entry(tmp_path):
    from agent.homelab.models import MCPServerEntry

    return MCPServerEntry("pi1", "pi1.local", "svc", tmp_path / "mcpkey", tmp_path / "kh", "familia-mcp")


class MCPFake(Fake):
    def __init__(self, login_stderr="", login_rc=0, **kw):
        super().__init__(**kw)
        self.login = (login_rc, login_stderr)

    def __call__(self, argv, input_text=None, interactive=False):
        res = super().__call__(argv, input_text, interactive)
        if argv[0] == "ssh" and argv[-1].startswith("getent"):
            return sp.RunResult(0, "svc:x:1:1::/var/lib/svc:/bin/sh\n")
        if argv[0] == "ssh-keyscan":
            return sp.RunResult(0, "pi1.local ssh-ed25519 AAAAhost\n")
        if argv[:2] == ["ssh-keygen", "-lf"]:
            return sp.RunResult(0, "256 SHA256:zzz pi1.local (ED25519)\n")
        if argv[0] == "ssh" and "-F" in argv:  # the MCP login check
            return sp.RunResult(self.login[0], "", self.login[1])
        return res


def test_mcp_install_uses_admin_key_not_mcp_key_and_forced_command(tmp_path):
    r = MCPFake()
    p = _prov(tmp_path, r)
    p.ensure_admin_key()
    p.ensure_mcp_key()
    assert p.install_mcp_key_forced_command(_host(), "familia-mcp", "svc").ok
    for argv, _, _ in r.calls[2:]:
        assert str(p.admin_key_path) in argv
        assert str(p.mcp_key_path) not in argv
    argv, inp, interactive = r.calls[-1]
    assert interactive and inp is None and "-t" in argv
    import base64, re
    b64 = re.search(r"printf %s '?([A-Za-z0-9+/=]+)'? \| base64 -d", argv[-1]).group(1)
    assert base64.b64decode(b64).decode().startswith('restrict,command="familia-mcp" ')


def test_setup_mcp_pins_known_hosts_mode_600_and_verifies(tmp_path):
    r = MCPFake()
    p = _prov(tmp_path, r)
    entry = _entry(tmp_path)
    res = p.setup_mcp(_host(), entry)
    assert res.ok and "verified" in res.message
    assert entry.known_hosts_path.read_text() == "pi1.local ssh-ed25519 AAAAhost\n"
    assert _mode(entry.known_hosts_path) == 0o600
    argv, inp, _ = r.calls[-1]
    assert argv[-2:] == ["svc@pi1.local", "familia-mcp"] and inp == ""


def test_setup_mcp_reports_first_stderr_line_on_login_failure(tmp_path):
    p = _prov(tmp_path, MCPFake(login_rc=255, login_stderr="Permission denied (publickey).\nmore\n"))
    res = p.setup_mcp(_host(), _entry(tmp_path))
    assert not res.ok and "Permission denied (publickey)." in res.message and "more" not in res.message


def test_setup_mcp_declined_does_not_pin(tmp_path):
    r = Fake()
    entry = _entry(tmp_path)
    res = _prov(tmp_path, r, confirm=False).setup_mcp(_host(), entry)
    assert not res.ok and not entry.known_hosts_path.exists()
    assert not any(c[0][0] == "ssh-keyscan" for c in r.calls)


def test_pin_known_hosts_scan_failure_writes_nothing(tmp_path):
    kh = tmp_path / "kh"
    with pytest.raises(RuntimeError):
        _prov(tmp_path, Fake()).pin_known_hosts(_host(), kh)  # empty scan output
    assert not kh.exists()


# --- discovery: no IPs anywhere (Req 2.4) ---------------------------------------


def test_discovery_output_and_inventory_contain_no_ips(tmp_path):
    names = {"10.2.3.4": "pidata.local", "10.2.3.5": "10.2.3.5", "10.2.3.6": "192.0.2.11.local"}
    hosts = scan_ssh_hosts(
        "10.2.3.0/24", connector=lambda ip, p, t: ip in names, resolver=names.get
    )
    assert [h.hostname for h in hosts] == ["pidata.local"]
    out = []
    chosen = select_hosts(hosts, lambda _: "all", out.append)
    path = tmp_path / "hosts.yml"
    add_selected_to_inventory(HostInventory([], path=path), chosen, "pi")
    blob = "\n".join(out) + repr(hosts) + path.read_text()
    assert not IP_RE.search(blob)


def test_discovered_host_has_no_ip_field():
    assert [f for f in DiscoveredHost.__dataclass_fields__] == ["hostname"]
