from __future__ import annotations

import stat

import pytest

from agent.homelab import safety


@pytest.mark.parametrize(
    "cmd",
    ["rm -rf /tmp/x", "sudo reboot", "mkfs.ext4 /dev/sda1", "dd if=/dev/zero of=/dev/sda",
     "ufw disable", "useradd bob", "vi /etc/ssh/sshd_config", "fdisk /dev/sda"],
)
def test_destructive(cmd):
    assert safety.is_destructive(cmd)


@pytest.mark.parametrize("cmd", ["ls -la", "uptime", "cat /etc/hostname", "dd --help"])
def test_not_destructive(cmd):
    assert not safety.is_destructive(cmd)


def test_redact_secrets():
    text = "password=hunter2 Bearer abc.def AKIAABCDEFGHIJKLMNOP token: xyz ok"
    out = safety.redact(text)
    for s in ("hunter2", "abc.def", "AKIAABCDEFGHIJKLMNOP", "xyz"):
        assert s not in out
    assert safety.REDACTION_MARKER in out
    assert out.endswith("ok")


def test_gate_matrix():
    seen = []

    def yes(p):
        seen.append(p)
        return True

    assert safety.gate("local", "ls", safe_mode=False, confirm_fn=yes) is None
    assert seen == []
    assert safety.gate("pidata", "ls", safe_mode=True, confirm_fn=yes) is None
    assert "pidata" in seen[0] and "ls" in seen[0]
    assert safety.gate("pidata", "rm -rf /", safe_mode=False, confirm_fn=lambda p: False) == safety.REJECTION_MESSAGE


def test_safe_mode_default_on():
    assert safety.is_safe_mode() is True


def test_audit_log_redacted_tab_separated(private_dir):
    safety.append_audit_log("pidata", "curl -H 'x' password=s3cret\nuptime", 0)
    safety.append_audit_log("local", "ls", None)
    log = private_dir / "audit.log"
    lines = log.read_text().splitlines()
    assert len(lines) == 2
    ts, target, cmd, code = lines[0].split("\t")
    assert target == "pidata" and code == "0" and "s3cret" not in cmd
    assert lines[1].split("\t")[3] == ""
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
