import re
from pathlib import Path

import pytest

from agent.homelab import steering
from agent.homelab.steering import STEERING_TEMPLATE, install_steering_profile


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert Path.home() == tmp_path
    return tmp_path


def test_creates_directory_and_file(fake_home):
    path = install_steering_profile()
    assert path == fake_home / ".kiro" / "steering" / "homelab-profile.md"
    text = path.read_text(encoding="utf-8")
    assert text == STEERING_TEMPLATE
    assert text.startswith("---\ninclusion: always\n---")


def test_template_has_no_sensitive_data():
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", STEERING_TEMPLATE)
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", STEERING_TEMPLATE)
    assert "PRIVATE KEY" not in STEERING_TEMPLATE


def test_template_covers_required_topics():
    for needle in (
        "KDE Neon", "BMAX B9", "mcpserver.local", "pidata.local", "NextCloudPi",
        "Spanish", "Terraform", "*.example", "Private_Config_Dir",
        "Existing_Backup", "`homelab` folder", "Destructive_Command",
        "SSH aliases", "key-based", "Admin_Key",
    ):
        assert needle in STEERING_TEMPLATE, needle


def test_declined_overwrite_keeps_content(fake_home):
    path = steering.steering_path()
    path.parent.mkdir(parents=True)
    path.write_text("mine")
    install_steering_profile(confirm_fn=lambda _: False)
    assert path.read_text() == "mine"


def test_confirmed_overwrite_and_force(fake_home):
    path = steering.steering_path()
    path.parent.mkdir(parents=True)
    path.write_text("mine")
    install_steering_profile(confirm_fn=lambda _: True)
    assert path.read_text() == STEERING_TEMPLATE
    path.write_text("mine")

    def boom(_):
        raise AssertionError("must not prompt when force=True")

    install_steering_profile(force=True, confirm_fn=boom)
    assert path.read_text() == STEERING_TEMPLATE
