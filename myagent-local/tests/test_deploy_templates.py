"""Unit tests for deployment step templates (Requirements 12.2, 12.4, 12.5)."""
import shlex

import pytest

from agent.homelab import deploy


def _all_steps():
    return deploy.install_service_steps(
        "pidata", "mysvc", "/opt/mysvc/venv/bin/run", "/tmp/c.env", "/etc/mysvc/c.env",
        "/opt/mysvc/venv", "/tmp/req.txt",
    )


def test_service_user_is_idempotent_system_nologin_with_custom_home():
    cmd = deploy.service_user_step("pidata", "mysvc", home="/srv/my svc")["command"]
    assert cmd.startswith("id -u mysvc >/dev/null 2>&1 || sudo useradd --system")
    assert "--shell /usr/sbin/nologin" in cmd
    assert "--home-dir '/srv/my svc'" in cmd
    assert "/var/lib/mysvc" in deploy.service_user_step("pidata", "mysvc")["command"]


def test_config_steps_upload_then_install_mode_600_owned_by_service_user():
    up, inst = deploy.config_file_steps("mysvc", "/tmp/c.env", "/etc/mysvc/c.env")
    assert up["upload"]["local_path"] == "/tmp/c.env" and "command" not in up
    stage = up["upload"]["remote_path"]
    assert not stage.startswith("/")  # not world-readable /tmp
    assert "install -m 600 -o mysvc -g mysvc" in inst["command"]
    assert stage in inst["command"] and "/etc/mysvc/c.env" in inst["command"]
    assert "rm -f" in inst["command"]
    assert inst["target_path"] == "/etc/mysvc/c.env"
    assert "install -d -o mysvc -g mysvc /etc/mysvc" in inst["command"]


def test_systemd_unit_runs_as_service_user_and_is_enabled():
    unit_step, enable = deploy.systemd_unit_steps("mysvc", "/bin/run --x", "Mi servicio")
    assert unit_step["target_path"] == "/etc/systemd/system/mysvc.service"
    # Recover the unit text from the quoted printf argument.
    unit = shlex.split(unit_step["command"].split(" | ")[0])[2]
    assert "User=mysvc\n" in unit and "Group=mysvc\n" in unit
    assert "ExecStart=/bin/run --x\n" in unit
    assert "Description=Mi servicio\n" in unit
    assert "WantedBy=multi-user.target" in unit
    assert "sudo tee /etc/systemd/system/mysvc.service" in unit_step["command"]
    assert "daemon-reload" in enable["command"]
    assert "enable --now mysvc" in enable["command"]


def test_venv_steps_hash_verified_install_as_service_user():
    up, create, pip = deploy.python_venv_steps("mysvc", "/opt/mysvc/venv/", "/tmp/req.txt", python="python3.11")
    assert up["upload"]["local_path"] == "/tmp/req.txt"
    assert "sudo -u mysvc python3.11 -m venv /opt/mysvc/venv/" in create["command"]
    assert "/opt/mysvc/venv/requirements.txt" in create["command"]
    assert "sudo -u mysvc /opt/mysvc/venv/bin/pip install" in pip["command"]
    assert "--require-hashes" in pip["command"]
    assert "-r /opt/mysvc/venv/requirements.txt" in pip["command"]


def test_install_service_steps_order_and_optional_parts():
    descs = [s["description"] for s in _all_steps()]
    assert "usuario" in descs[0]
    assert any("virtualenv" in d for d in descs)
    assert any("unidad systemd" in d for d in descs)
    idx = {k: next(i for i, d in enumerate(descs) if k in d)
           for k in ("usuario", "virtualenv", "Instalar /etc", "unidad systemd")}
    assert idx["usuario"] < idx["virtualenv"] < idx["Instalar /etc"] < idx["unidad systemd"]

    minimal = deploy.install_service_steps("pidata", "mysvc", "/bin/run")
    assert len(minimal) == 3  # user + unit + enable
    assert not any("upload" in s for s in minimal)
    assert "/etc/mysvc/mysvc.conf" in "".join(
        s.get("target_path", "") for s in deploy.install_service_steps(
            "pidata", "mysvc", "/bin/run", local_config="/tmp/c"))


def test_python_service_requires_requirements_file():
    with pytest.raises(ValueError):
        deploy.install_service_steps("pidata", "mysvc", "/bin/run", python_venv_dir="/opt/v")


def test_templates_are_valid_plan_steps_and_never_embed_secret_content(tmp_path):
    secret = tmp_path / "s.env"
    secret.write_text("PASSWORD=hunter2hunter2")
    steps = deploy.install_service_steps(
        "pidata", "mysvc", "/bin/run", str(secret), "/etc/mysvc/s.env",
        "/opt/mysvc/venv", str(tmp_path / "req.txt"),
    )
    parsed = deploy._parse_steps("pidata", steps)
    assert isinstance(parsed, list) and len(parsed) == len(steps)
    assert "hunter2" not in "\n".join(s.command for s in parsed)
    uploads = [s.upload for s in parsed if s.upload]
    assert len(uploads) == 2 and str(secret) in [u[0] for u in uploads]


def test_destructive_free_and_shell_quoting_of_hostile_names():
    steps = deploy.config_file_steps("svc", "/tmp/a b", "/etc/svc/my file.conf")
    cmd = steps[1]["command"]
    assert "'/etc/svc/my file.conf'" in cmd
    assert "/tmp/a b" not in cmd  # local path only used in the scp upload
