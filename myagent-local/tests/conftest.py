"""Shared fixtures. Everything is confined to pytest's tmp_path so tests never
touch the real ~/.ssh, ~/.kiro or ~/.config."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest


@pytest.fixture
def fake_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary HOME with empty ~/.ssh and ~/.kiro/steering directories."""
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh").chmod(0o700)
    (home / ".kiro" / "steering").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    return home


@pytest.fixture
def private_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary Private_Config_Dir (mode 700), wired via MYAGENT_HOMELAB_DIR."""
    d = tmp_path / "myagent-homelab"
    d.mkdir()
    d.chmod(stat.S_IRWXU)
    monkeypatch.setenv("MYAGENT_HOMELAB_DIR", str(d))
    return d


@pytest.fixture(autouse=True)
def _guard_real_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point HOME at a throwaway dir by default so no test can reach real
    ~/.ssh or ~/.kiro by accident."""
    safe = tmp_path / "default-home"
    safe.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(safe))
    monkeypatch.delenv("MYAGENT_HOMELAB_DIR", raising=False)


@pytest.fixture(autouse=True)
def _no_local_embedding_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """El .env local (cargado por agent.config) no debe cambiar el resultado de los tests."""
    for var in ("MYAGENT_EMBED_LEGACY_NO_PREFIX", "EMBED_QUERY_PREFIX", "EMBED_DOC_PREFIX"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def _reset_session_read_approval():
    """La aprobación de lecturas para la conversación es global: se limpia en cada test."""
    from agent.homelab import safety

    safety.approve_reads_for_session(False)
    yield
    safety.approve_reads_for_session(False)
