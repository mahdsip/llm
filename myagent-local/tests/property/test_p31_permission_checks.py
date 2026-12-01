# Feature: homelab-cli-agent, Property 31: Permission checks correctly classify directory and file modes
"""**Validates: Requirements 8.6**"""

from __future__ import annotations

import itertools
import os
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from agent.homelab.private_config import check_permissions

modes = st.integers(min_value=0, max_value=0o777)
_counter = itertools.count()


def _fresh_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    d = tmp_path / f"cfg-{next(_counter)}"
    d.mkdir()
    monkeypatch.setenv("MYAGENT_HOMELAB_DIR", str(d))
    return d


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(mode=modes)
def test_directory_mode_passes_iff_700(tmp_path, monkeypatch, mode):
    d = _fresh_dir(tmp_path, monkeypatch)
    os.chmod(d, mode)
    try:
        findings = check_permissions()
    finally:
        os.chmod(d, 0o700)
    dir_findings = [f for f in findings if f.is_dir]
    assert len(dir_findings) == 1
    assert dir_findings[0].actual_mode == mode
    assert dir_findings[0].passed == (mode == 0o700)


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(mode=modes)
def test_file_mode_passes_iff_600(tmp_path, monkeypatch, mode):
    d = _fresh_dir(tmp_path, monkeypatch)
    d.chmod(0o700)
    f = d / "secret.yml"
    f.write_text("x")
    os.chmod(f, mode)
    try:
        findings = check_permissions()
    finally:
        os.chmod(f, 0o600)
    file_findings = [x for x in findings if not x.is_dir]
    assert len(file_findings) == 1
    assert file_findings[0].actual_mode == mode
    assert file_findings[0].passed == (mode == 0o600)
