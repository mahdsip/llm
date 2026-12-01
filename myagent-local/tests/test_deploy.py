"""Unit tests for deploy.py using fakes only (no real hosts)."""
from __future__ import annotations

import pytest

from agent.homelab import deploy
from agent.homelab.inventory import HostInventory
from agent.homelab.models import PiHost

ALLOWED = PiHost("pidata", "pidata.local", "pi", "data", True)
DENIED = PiHost("pimedia", "pimedia.local", "pi", "media", False)


class Fake:
    def __init__(self, existing=(), status="active", fail_on=None):
        self.cmds, self.uploads, self.confirms = [], [], []
        self.existing, self.status, self.fail_on = set(existing), status, fail_on
        self.answer = True

    def exec(self, alias, command):
        self.cmds.append(command)
        if command.startswith("test -e"):
            hit = any(p in command for p in self.existing)
            return ("MYAGENT_EXISTS" if hit else "MYAGENT_MISSING") + "\n[exit code: 0]"
        if self.fail_on and self.fail_on in command:
            return "boom\n[exit code: 1]"
        if command.startswith("systemctl is-active"):
            return f"{self.status}\n[exit code: {0 if self.status == 'active' else 3}]"
        if command.startswith("journalctl"):
            return "line1\nline2\n[exit code: 0]"
        return "[exit code: 0]"

    def transfer(self, alias, local, remote, direction):
        self.uploads.append((local, remote, direction))
        return "[exit code: 0]"

    def confirm(self, text):
        self.confirms.append(text)
        return self.answer


@pytest.fixture
def fake(monkeypatch):
    f = Fake()
    monkeypatch.setattr(deploy.remote_tools, "_load_inventory", lambda: HostInventory([ALLOWED, DENIED]))
    monkeypatch.setattr(deploy, "remote_exec", f.exec)
    monkeypatch.setattr(deploy, "remote_file_transfer", f.transfer)
    monkeypatch.setattr(deploy, "confirm", f.confirm)
    return f


def steps(*cmds):
    return [{"description": f"s{i}", "command": c} for i, c in enumerate(cmds)]


def test_disallowed_host_names_flag_and_runs_nothing(fake):
    out = deploy.deploy_plan("pimedia", steps("echo hi"))
    assert "deployment_allowed" in out
    assert fake.cmds == [] and fake.confirms == []


def test_single_plan_confirmation_and_all_steps_run(fake):
    out = deploy.deploy_plan("pidata", steps("a", "b", "c"))
    assert len(fake.confirms) == 1
    assert fake.cmds == ["a", "b", "c"]
    assert "completado" in out


def test_decline_plan_runs_nothing(fake):
    fake.answer = False
    deploy.deploy_plan("pidata", steps("a"))
    assert fake.cmds == []


def test_existing_target_asks_overwrite(fake):
    fake.existing = {"/etc/x.conf"}
    plan = [{"description": "w", "command": "w", "target_path": "/etc/x.conf"}]
    deploy.deploy_plan("pidata", plan)
    assert len(fake.confirms) == 2
    fake.confirms.clear()
    fake.existing = set()
    deploy.deploy_plan("pidata", plan)
    assert len(fake.confirms) == 1


def test_overwrite_declined_stops(fake):
    fake.existing = {"/etc/x.conf"}
    plan = [{"description": "w", "command": "w", "target_path": "/etc/x.conf"}, *steps("after")]
    fake.answer = True
    answers = iter([True, False])
    fake.confirm = lambda t: next(answers)
    deploy.confirm = fake.confirm
    deploy.deploy_plan("pidata", plan)
    assert "w" not in fake.cmds and "after" not in fake.cmds


def test_stops_at_first_failure(fake):
    fake.fail_on = "b"
    out = deploy.deploy_plan("pidata", steps("a", "b", "c"))
    assert fake.cmds == ["a", "b"]
    assert "FALLÓ" in out


def test_secret_in_command_is_refused(fake):
    out = deploy.deploy_plan("pidata", steps("export token=abc123SECRET"))
    assert "abc123SECRET" not in out and fake.cmds == []


def test_secret_upload_uses_scp_only(fake, tmp_path):
    secret = tmp_path / "s.env"
    secret.write_text("PASSWORD=hunter2hunter2")
    plan = deploy.config_file_steps("svc", str(secret), "/etc/svc/svc.env")
    out = deploy.deploy_plan("pidata", plan)
    assert fake.uploads and fake.uploads[0][2] == "upload"
    assert "hunter2" not in out + "".join(fake.cmds) + "".join(fake.confirms)


def test_smoke_pass_and_fail(fake):
    assert "OK" in deploy.deploy_smoke_check("pidata", "svc")
    fake.status = "failed"
    fake.cmds.clear()
    out = deploy.deploy_smoke_check("pidata", "svc")
    assert "FALLÓ" in out and "line1" in out
    assert fake.cmds[-1].startswith("journalctl")


def test_smoke_rejects_bad_service_name(fake):
    assert "no válido" in deploy.deploy_smoke_check("pidata", "x; rm -rf /")
    assert fake.cmds == []


def test_templates_content():
    s = deploy.install_service_steps(
        "pidata", "mysvc", "/opt/mysvc/bin/run", "c.env", "/etc/mysvc/c.env",
        "/opt/mysvc/venv", "req.txt",
    )
    text = "\n".join(x.get("command", "") for x in s)
    assert "useradd --system" in text and "nologin" in text
    assert "install -m 600 -o mysvc -g mysvc" in text
    assert "User=mysvc" in text and "daemon-reload" in text
    assert "--require-hashes" in text and "-m venv" in text
    assert any("upload" in x for x in s)
