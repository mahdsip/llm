from __future__ import annotations

import stat

import pytest

from agent.homelab.errors import PrivateConfigInGitRepoError
from agent.homelab.private_config import (
    check_permissions,
    ensure_private_config_dir,
    private_config_dir,
)


def test_default_dir_uses_home(monkeypatch, tmp_path):
    home = tmp_path / "h"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("MYAGENT_HOMELAB_DIR", raising=False)
    assert private_config_dir() == home / ".config" / "myagent-homelab"


def test_env_override(private_dir):
    assert private_config_dir() == private_dir


def test_ensure_creates_mode_700(monkeypatch, tmp_path):
    target = tmp_path / "a" / "b"
    monkeypatch.setenv("MYAGENT_HOMELAB_DIR", str(target))
    path = ensure_private_config_dir()
    assert stat.S_IMODE(path.stat().st_mode) == 0o700


def test_refuses_dir_inside_git_repo(monkeypatch, tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    monkeypatch.setenv("MYAGENT_HOMELAB_DIR", str(tmp_path / "repo" / "sub"))
    with pytest.raises(PrivateConfigInGitRepoError):
        private_config_dir()
    with pytest.raises(PrivateConfigInGitRepoError):
        ensure_private_config_dir()


def test_check_permissions_classifies_modes(private_dir):
    good = private_dir / "hosts.yml"
    bad = private_dir / ".env"
    good.write_text("x")
    bad.write_text("x")
    good.chmod(0o600)
    bad.chmod(0o644)
    by_name = {f.path.name: f for f in check_permissions()}
    assert by_name[private_dir.name].passed
    assert by_name["hosts.yml"].passed
    assert not by_name[".env"].passed
    private_dir.chmod(0o755)
    assert not check_permissions()[0].passed


def test_check_permissions_missing_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("MYAGENT_HOMELAB_DIR", str(tmp_path / "nope"))
    assert check_permissions() == []
