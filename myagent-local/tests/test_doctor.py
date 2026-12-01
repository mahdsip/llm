from __future__ import annotations

from pathlib import Path

import pytest

from agent.homelab import doctor
from agent.homelab.mcp_client import save_settings
from agent.homelab.models import MCPServerEntry
from agent.homelab.ssh_provision import ADMIN_KEY_NAME, MCP_KEY_NAME


def _run(tmp_path: Path, **kw):
    kw.setdefault("ollama_probe", lambda h: True)
    kw.setdefault("mcp_probe", lambda e: True)
    kw.setdefault("backup_probe", lambda loc: True)
    kw.setdefault("ssh_dir", tmp_path / "ssh")
    kw.setdefault("repo_root", tmp_path / "repo")
    return {r.name: r for r in doctor.run_checks(**kw)}


def _good_env(tmp_path: Path, private_dir: Path):
    ssh = tmp_path / "ssh"
    ssh.mkdir()
    (ssh / ADMIN_KEY_NAME).write_text("admin")
    (ssh / MCP_KEY_NAME).write_text("mcp")
    hooks = tmp_path / "repo" / ".git" / "hooks"
    hooks.mkdir(parents=True)
    h = hooks / "pre-commit"
    h.write_text("#!/bin/sh\npython -m agent.homelab.git_secrets scan-staged\n")
    h.chmod(0o755)
    inv = private_dir / "hosts.yml"
    inv.write_text(
        "- {alias: a, hostname: a.local, ssh_user: pi, role: web, deployment_allowed: false}\n"
    )
    inv.chmod(0o600)


def test_all_pass(tmp_path, private_dir):
    _good_env(tmp_path, private_dir)
    res = _run(tmp_path)
    assert all(r.passed for r in res.values()), [r for r in res.values() if not r.passed]


def test_failures_carry_fix_command(tmp_path, private_dir):
    res = _run(
        tmp_path,
        ollama_probe=lambda h: False,
    )
    failed = [r for r in res.values() if not r.passed]
    assert len(failed) >= 5
    assert all(r.fix_command for r in failed)


def test_same_key_fails_separation(tmp_path, private_dir):
    _good_env(tmp_path, private_dir)
    (tmp_path / "ssh" / MCP_KEY_NAME).write_text("admin")
    assert not _run(tmp_path)["MCP_Key separate from Admin_Key"].passed


def test_permissions_and_mcp_and_backup(tmp_path, private_dir):
    _good_env(tmp_path, private_dir)
    (private_dir / "hosts.yml").chmod(0o644)
    save_settings(
        [MCPServerEntry("srv", "srv.local", "pi", tmp_path / "k", tmp_path / "kh", "x")]
    )
    (private_dir / "backup.yml").write_text("location: pidata.local:/bk\n")
    res = _run(tmp_path, mcp_probe=lambda e: False, backup_probe=lambda l: False)
    assert not res["MCP server 'srv' reachable"].passed
    assert not res["Private_Config_Dir permissions (dir 700, files 600)"].passed
    b = [r for r in res.values() if r.name.startswith("Existing_Backup")]
    assert len(b) == 1 and not b[0].passed and b[0].fix_command


def test_backup_check_absent_when_unconfigured(tmp_path, private_dir):
    assert not [n for n in _run(tmp_path) if n.startswith("Existing_Backup")]


def test_git_repo_config_dir_reported_as_failure(tmp_path, monkeypatch):
    repo = tmp_path / "r"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setenv("MYAGENT_HOMELAB_DIR", str(repo / "cfg"))
    res = _run(tmp_path)
    r = res["Private_Config_Dir permissions (dir 700, files 600)"]
    assert not r.passed and r.fix_command
    assert all(x.fix_command for x in res.values() if not x.passed)


def test_backup_paths_exclude_private_keys(fake_home, private_dir):
    paths = doctor.backup_paths()
    assert private_dir in paths and private_dir / "hosts.yml" in paths
    assert not any(p.name.startswith("id_") for p in paths)
    assert fake_home / ".ssh" / "config" in paths
