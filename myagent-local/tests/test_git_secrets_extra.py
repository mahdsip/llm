"""Extra Secret_Scanner tests: hook install idempotence, hook behaviour, history, allow-list.

All git activity happens in throwaway repos under tmp_path with an isolated HOME/global config.
Validates: Requirements 7.7, 7.8
"""
from __future__ import annotations

import os
import stat
import subprocess

import pytest

from agent.homelab import git_secrets as gs


@pytest.fixture(autouse=True)
def _isolated_git_env(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def git(repo, *args, check=True):
    return subprocess.run(["git", *args], cwd=repo, check=check, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "user.email", "t@example.com")
    git(r, "config", "user.name", "t")
    git(r, "config", "commit.gpgsign", "false")
    return r


def _commit(repo, name, content, msg="c"):
    (repo / name).write_text(content)
    git(repo, "add", name)
    return git(repo, "commit", "-qm", msg, check=False)


def test_hook_install_is_idempotent_and_executable(repo):
    gs.install_pre_commit_hook(repo)
    hook = repo / ".git" / "hooks" / "pre-commit"
    first = hook.read_text()
    gs.install_pre_commit_hook(repo)
    assert hook.read_text() == first
    assert first.count(gs._HOOK_MARKER) == 1
    mode = hook.stat().st_mode
    assert mode & stat.S_IXUSR and mode & stat.S_IXGRP and mode & stat.S_IXOTH
    assert first.startswith("#!/bin/sh")


def test_hook_install_creates_missing_hooks_dir(repo):
    hooks = repo / ".git" / "hooks"
    for p in hooks.iterdir():
        p.unlink()
    hooks.rmdir()
    gs.install_pre_commit_hook(repo)
    assert os.access(hooks / "pre-commit", os.X_OK)


def test_hook_allows_clean_commit(repo):
    gs.install_pre_commit_hook(repo)
    r = _commit(repo, "ok.txt", "nothing secret here\n")
    assert r.returncode == 0
    assert git(repo, "rev-list", "--count", "HEAD").stdout.strip() == "1"


def test_hook_blocks_planted_secret_without_commit(repo):
    gs.install_pre_commit_hook(repo)
    r = _commit(repo, "creds.env", "x=1\nAWS=AKIAABCDEFGHIJKLMNOP\n")
    assert r.returncode != 0
    assert "creds.env:2: aws_key" in r.stderr
    assert "AKIAABCDEFGHIJKLMNOP" not in r.stderr + r.stdout
    assert git(repo, "rev-parse", "--verify", "HEAD", check=False).returncode != 0


def test_hook_allows_dot_local_hostname(repo):
    gs.install_pre_commit_hook(repo)
    assert _commit(repo, "h.txt", "ssh pi@node1.local\n").returncode == 0


def test_history_finds_secret_in_older_commit_with_location(repo):
    _commit(repo, "a.txt", "line1\npassword = oldsecret\n", "old")
    _commit(repo, "b.txt", "fine\n", "mid")
    _commit(repo, "a.txt", "line1\nremoved\n", "remove")
    findings = gs.scan_history(repo)
    assert [(f.file_path, f.line_number, f.pattern_name) for f in findings] == [
        ("a.txt", 2, "password_assignment")
    ]
    assert "oldsecret" not in repr(findings)


def test_history_scans_other_branches(repo):
    _commit(repo, "a.txt", "clean\n")
    git(repo, "checkout", "-qb", "feature")
    _commit(repo, "k.pem", "-----BEGIN PRIVATE KEY-----\n")
    git(repo, "checkout", "-q", "-")
    assert [f.pattern_name for f in gs.scan_history(repo)] == ["pem_header"]


def test_history_empty_repo_and_clean_repo(repo):
    assert gs.scan_history(repo) == []
    _commit(repo, "a.txt", "hello\n")
    assert gs.scan_history(repo) == []


def test_allowlist_applies_to_staged_and_history(repo):
    _commit(repo, "a.txt", "ip 10.9.8.7\nhost a.local\n")
    assert [f.pattern_name for f in gs.scan_history(repo)] == ["ipv4"]
    assert gs.scan_history(repo, ["10.9.8.7"]) == []
    (repo / "b.txt").write_text("ip 10.9.8.7\n")
    git(repo, "add", "b.txt")
    assert len(gs.scan_staged_changes(repo)) == 1
    assert gs.scan_staged_changes(repo, ["10.9.8.7"]) == []


def test_allowlist_does_not_mask_other_secrets_on_same_line():
    text = "pi1.local password = hunter2"
    assert [f.pattern_name for f in gs.scan_text(text, "f")] == ["password_assignment"]


def test_main_exit_codes(repo, monkeypatch):
    monkeypatch.chdir(repo)
    assert gs.main(["scan-staged"]) == 0
    (repo / "a.txt").write_text("password = x1\n")
    git(repo, "add", "a.txt")
    assert gs.main(["scan-staged"]) == 1
    assert gs.main(["bogus"]) == 2
