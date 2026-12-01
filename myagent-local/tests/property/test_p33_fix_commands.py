# Feature: homelab-cli-agent, Property 33: Failing checks always carry a fix command
"""**Validates: Requirements 11.3**

Every probe, path and the Private_Config_Dir live in a per-example temp dir;
the real ~/.ssh, ~/.kiro, private config dir and hosts are never touched.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from agent.homelab import doctor
from agent.homelab.mcp_client import save_settings
from agent.homelab.models import MCPServerEntry
from agent.homelab.private_config import ENV_VAR
from agent.homelab.ssh_provision import ADMIN_KEY_NAME, MCP_KEY_NAME

_word = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789-", min_size=1, max_size=8)
_probe_mode = st.sampled_from(["true", "false", "raise"])


def _mk_probe(mode: str):
    def probe(_arg):
        if mode == "raise":
            raise RuntimeError("probe boom")
        return mode == "true"

    return probe


@st.composite
def scenarios(draw):
    return {
        "ollama": draw(_probe_mode),
        "mcp": draw(_probe_mode),
        "backup": draw(_probe_mode),
        "admin_key": draw(st.sampled_from(["absent", "present"])),
        "mcp_key": draw(st.sampled_from(["absent", "same", "different"])),
        "private": draw(st.sampled_from(["ok", "missing", "in_git"])),
        "hosts": draw(st.sampled_from(["absent", "malformed", "valid"])),
        "hosts_mode": draw(st.sampled_from([0o600, 0o644, 0o666, 0o400])),
        "mcp_settings": draw(st.sampled_from(["absent", "malformed", "entries"])),
        "aliases": draw(st.lists(_word, min_size=1, max_size=3, unique=True)),
        "backup_loc": draw(
            st.one_of(st.none(), st.builds(lambda h, p: f"{h}.local:/{p}", _word, _word))
        ),
        "hook": draw(st.sampled_from(["absent", "no_repo", "non_exec", "no_marker", "good"])),
        "ollama_host": draw(st.one_of(st.none(), st.just("http://127.0.0.1:1"))),
    }


def _build(root: Path, s: dict):
    ssh = root / "ssh"
    ssh.mkdir()
    if s["admin_key"] == "present":
        (ssh / ADMIN_KEY_NAME).write_text("admin")
    if s["mcp_key"] != "absent":
        (ssh / MCP_KEY_NAME).write_text("admin" if s["mcp_key"] == "same" else "mcp")

    repo = root / "repo"
    repo_root: Path | None = repo
    if s["hook"] == "no_repo":
        repo_root = None
    else:
        (repo / ".git" / "hooks").mkdir(parents=True)
        hook = repo / ".git" / "hooks" / "pre-commit"
        if s["hook"] != "absent":
            hook.write_text(
                "#!/bin/sh\ngit_secrets\n" if s["hook"] != "no_marker" else "#!/bin/sh\n"
            )
            hook.chmod(0o644 if s["hook"] == "non_exec" else 0o755)

    if s["private"] == "in_git":
        base = root / "gitwork"
        (base / ".git").mkdir(parents=True)
        priv = base / "priv"
    else:
        priv = root / "priv"
    if s["private"] != "missing":
        priv.mkdir(parents=True, exist_ok=True)
        priv.chmod(0o700)
    os.environ[ENV_VAR] = str(priv)

    inv_path = priv / "hosts.yml"
    mcp_path = priv / "mcp_servers.yml"
    if s["private"] != "missing":
        if s["hosts"] == "malformed":
            inv_path.write_text("::: [not yaml")
        elif s["hosts"] == "valid":
            inv_path.write_text(
                "- {alias: a, hostname: a.local, ssh_user: pi, role: web, "
                "deployment_allowed: false}\n"
            )
        if s["hosts"] != "absent":
            inv_path.chmod(s["hosts_mode"])
        if s["mcp_settings"] == "malformed":
            mcp_path.write_text("::: [not yaml")
            mcp_path.chmod(0o600)
        elif s["mcp_settings"] == "entries":
            save_settings(
                [
                    MCPServerEntry(a, f"{a}.local", "pi", root / "k", root / "kh", "x")
                    for a in s["aliases"]
                ],
                mcp_path,
            )
        if s["backup_loc"]:
            (priv / "backup.yml").write_text(f"location: {s['backup_loc']}\n")
            (priv / "backup.yml").chmod(0o600)

    return {
        "ollama_host": s["ollama_host"],
        "ollama_probe": _mk_probe(s["ollama"]),
        "mcp_probe": _mk_probe(s["mcp"]),
        "backup_probe": _mk_probe(s["backup"]),
        "ssh_dir": ssh,
        "repo_root": repo_root,
        "inventory_path": inv_path,
        "mcp_settings_path": mcp_path,
    }


@settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(scenarios())
def test_failing_checks_always_carry_fix_command(s):
    saved_env = {k: os.environ.get(k) for k in (ENV_VAR, "HOME")}
    try:
        with tempfile.TemporaryDirectory() as td:
            os.environ["HOME"] = td  # never the real HOME
            kwargs = _build(Path(td), s)
            results = doctor.run_checks(**kwargs)
            assert results
            for r in results:
                if not r.passed:
                    assert isinstance(r.fix_command, str) and r.fix_command.strip(), r
    finally:
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
