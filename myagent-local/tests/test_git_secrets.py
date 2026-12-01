from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent.homelab import git_secrets as gs

ROOT = Path(__file__).resolve().parents[1]


def _git(repo, *a):
    subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    return tmp_path


@pytest.mark.parametrize("text,name", [
    ("key = AKIAABCDEFGHIJKLMNOP", "aws_key"),
    ("-----BEGIN RSA PRIVATE KEY-----", "pem_header"),
    ("password = hunter2", "password_assignment"),
    ("SECRET_KEY: abc", "secret_key_assignment"),
    ("host 10.1.2.3 here", "ipv4"),
    ("mac aa:bb:cc:dd:ee:ff", "mac_address"),
])
def test_detects(text, name):
    assert [f.pattern_name for f in gs.scan_text(text, "f")] == [name]


def test_allowlist_and_local():
    assert gs.scan_text("ssh pi@pi1.local", "f") == []
    assert gs.scan_text("password = changeme", "f", ["changeme"]) == []


def test_scan_staged_and_no_value(repo):
    (repo / "a.txt").write_text("ok\npassword = s3cr3tvalue\n")
    _git(repo, "add", "a.txt")
    fs = gs.scan_staged_changes(repo)
    assert [(f.file_path, f.line_number) for f in fs] == [("a.txt", 2)]
    assert "s3cr3tvalue" not in repr(fs)


def test_scan_history(repo):
    (repo / "a.txt").write_text("ip 192.0.2.15\n")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-qm", "x")
    (repo / "a.txt").write_text("clean\n")
    _git(repo, "commit", "-qam", "y")
    assert [f.pattern_name for f in gs.scan_history(repo)] == ["ipv4"]


def test_hook_installed_and_rejects(repo):
    gs.install_pre_commit_hook(repo)
    hook = repo / ".git" / "hooks" / "pre-commit"
    assert os.access(hook, os.X_OK)
    (repo / "a.txt").write_text("password = abc\n")
    _git(repo, "add", "a.txt")
    r = subprocess.run(["git", "commit", "-qm", "x"], cwd=repo, capture_output=True, text=True)
    assert r.returncode != 0
    assert "a.txt:1: password_assignment" in r.stderr
    assert "abc" not in r.stderr
