"""Unit tests for example files and .gitignore exclusions.

Missing-inventory message content (path + `myagent host init`) is already
covered by tests/test_inventory.py::test_load_missing_names_path_and_command.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent

EXPECTED = {
    "mcpserver": "mcp",
    "pidata": "backup-data",
    "nextcloudpi": "nextcloud",
    "pimonitor": "monitoring",
    "openvoice": "voice",
}


def test_hosts_example_has_exactly_five_aliases_and_roles():
    data = yaml.safe_load((ROOT / "hosts.example.yml").read_text(encoding="utf-8"))
    assert {h["alias"]: h["role"] for h in data} == EXPECTED
    assert len(data) == 5


def _check_ignore(rel: str) -> bool:
    r = subprocess.run(
        ["git", "check-ignore", "-q", rel],
        cwd=REPO,
        capture_output=True,
    )
    assert r.returncode in (0, 1), r.stderr
    return r.returncode == 0


@pytest.mark.parametrize(
    "path",
    [
        "myagent-local/hosts.yml",
        "myagent-local/mcp_servers.yml",
        "myagent-local/.env",
        "myagent-local/audit.log",
    ],
)
def test_real_files_are_gitignored(path):
    assert _check_ignore(path)


@pytest.mark.parametrize(
    "path",
    [
        "myagent-local/hosts.example.yml",
        "myagent-local/mcp_servers.example.yml",
        "myagent-local/.env.example",
    ],
)
def test_example_files_are_not_ignored(path):
    assert not _check_ignore(path)
