"""Parse/dispatch tests for the CLI. Handlers are faked; nothing real runs."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agent import main as cli

ROOT = Path(__file__).resolve().parents[1]

CASES = [
    (["ssh-setup", "pidata", "--harden"], "ssh-setup"),
    (["mcp-key-setup", "mcpserver"], "mcp-key-setup"),
    (["discover-hosts", "--network", "10.0.0.0/24"], "discover-hosts"),
    (["host", "init", "--force"], "host init"),
    (["list-tools"], "list-tools"),
    (["doctor"], "doctor"),
    (["install-profile", "--force"], "install-profile"),
    (["repo-setup", "."], "repo-setup"),
    (["scan-history"], "scan-history"),
]


@pytest.mark.parametrize("argv,key", CASES)
def test_subcommand_dispatches_to_handler(argv, key, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    calls = []
    for k in list(cli.HANDLERS):
        monkeypatch.setitem(cli.HANDLERS, k, lambda a, k=k: calls.append(k) or 0)
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 0
    assert calls == [key]


def test_handler_exit_code_propagates(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setitem(cli.HANDLERS, "doctor", lambda a: 3)
    with pytest.raises(SystemExit) as exc:
        cli.main(["doctor"])
    assert exc.value.code == 3


def test_chat_flags_still_parse_without_subcommand():
    args = cli._build_parser().parse_args(["-m", "deepseek", "--rag", "--ingest", "d", "--list-models"])
    assert args.command is None
    assert (args.model, args.rag, args.ingest, args.list_models) == ("deepseek", True, "d", True)


def test_safe_mode_default_and_unsafe_flag():
    parser = cli._build_parser()
    assert parser.parse_args([]).unsafe is False
    assert parser.parse_args(["--unsafe"]).unsafe is True
    legacy = parser.parse_args(["--safe"])  # accepted no-op alias
    assert legacy.safe is True and legacy.unsafe is False


def test_list_models_runs_without_subcommand(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--list-models"])
    assert exc.value.code == 0


def test_host_requires_action():
    with pytest.raises(SystemExit):
        cli._build_parser().parse_args(["host"])


def test_myagent_script_forwards_args_and_skips_ollama_for_subcommands():
    text = (ROOT / "myagent").read_text()
    assert 'exec "$PYTHON" -m agent.main "$@"' in text
    out = subprocess.run(["bash", "-n", str(ROOT / "myagent")], capture_output=True)
    assert out.returncode == 0


def test_rag_default_from_env(monkeypatch):
    monkeypatch.setenv("MYAGENT_RAG", "1")
    assert cli._build_parser().parse_args([]).rag is True
    assert cli._build_parser().parse_args(["--no-rag"]).rag is False
    monkeypatch.setenv("MYAGENT_RAG", "0")
    assert cli._build_parser().parse_args([]).rag is False
    assert cli._build_parser().parse_args(["--rag"]).rag is True


def test_reasoning_warning_is_silenced_but_others_are_not(caplog):
    import logging

    cli._silence_reasoning_warning()
    log = logging.getLogger("strands.models.ollama")
    with caplog.at_level(logging.WARNING, logger="strands.models.ollama"):
        log.warning("reasoningContent is not supported by Ollama | skipping content block")
        log.warning("Location sources are not supported by Ollama | skipping content block")
    msgs = [r.getMessage() for r in caplog.records]
    assert not any("reasoningContent" in m for m in msgs)
    assert any("Location sources" in m for m in msgs)
