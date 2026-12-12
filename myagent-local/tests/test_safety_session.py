"""Lecturas aprobables para toda la conversación; escrituras, siempre con pregunta."""
from __future__ import annotations

import pytest

from agent.homelab import safety
from agent.homelab.mcp_tools import is_read_only_mcp_tool

READS = ["ls -la /tmp", "df -h | grep nvme", "systemctl status ollama", "git log --oneline -3",
         "cd /tmp && ls", "journalctl -u ollama -n 20 2>/dev/null", 'find . -name "*.py"',
         "ip addr", "ollama list", "grep -r foo . | sort | uniq -c", "sed -n 1,5p f", "env"]
WRITES = ["rm x", "echo hola > f", "echo a >> f", "find . -delete", "sed -i s/a/b/ f",
          "sed 's/a/b/w out' f", "git commit -m x", "git push", "git branch nuevo", "git tag v1",
          "git config --global a b", "systemctl restart ollama", "sudo ls", "curl http://x",
          'python3 -c "print(1)"', "ls $(pwd)", "ls `pwd`", "cat f | tee g", "ip link set eth0 down",
          "mkdir d", "top", "docker rm x", "ollama rm x", "pip install x", "env rm x",
          'awk "BEGIN{system(1)}"', "xargs rm < lista", ""]


@pytest.mark.parametrize("cmd", READS)
def test_read_only(cmd):
    assert safety.is_read_only_command(cmd)


@pytest.mark.parametrize("cmd", WRITES)
def test_write(cmd):
    assert not safety.is_read_only_command(cmd)


def _answers(monkeypatch, *answers):
    asked = []
    it = iter(answers)

    def fake(prompt, allow_session):
        asked.append((prompt, allow_session))
        return next(it)

    monkeypatch.setattr(safety, "confirm_choice", fake)
    real = safety.confirm

    def fake_confirm(prompt):  # escrituras: sí/no
        asked.append((prompt, False))
        return next(it) == "yes"

    monkeypatch.setattr(safety, "confirm", fake_confirm)
    monkeypatch.setattr(safety, "_ORIGINAL_CONFIRM", fake_confirm)
    return asked


def test_session_approval_skips_later_reads_only(monkeypatch):
    asked = _answers(monkeypatch, "session", "yes")
    assert safety.gate("local", "ls /tmp", safe_mode=True) is None          # pregunta, "siempre"
    assert safety.gate("local", "df -h", safe_mode=True) is None            # ya no pregunta
    assert safety.gate("local", "rm /tmp/x", safe_mode=True) is None        # escritura: pregunta
    assert [a for _, a in asked] == [True, False]                           # en escritura no hay "siempre"


def test_write_is_always_asked_even_after_session_approval(monkeypatch):
    safety.approve_reads_for_session(True)
    asked = _answers(monkeypatch, "no", "no")
    assert safety.gate("local", "echo x > f", safe_mode=True) == safety.REJECTION_MESSAGE
    assert safety.gate("pidata", "x", safe_mode=True, read_only=False) == safety.REJECTION_MESSAGE
    assert len(asked) == 2


def test_destructive_is_never_a_read(monkeypatch):
    safety.approve_reads_for_session(True)
    asked = _answers(monkeypatch, "no")
    assert safety.gate("local", "reboot", safe_mode=True, read_only=True) == safety.REJECTION_MESSAGE
    assert asked and asked[0][1] is False and "DESTRUCTIVO" in asked[0][0]


def test_session_answer_not_offered_for_writes(monkeypatch):
    monkeypatch.setattr(safety.console, "input", lambda *a, **k: "siempre")
    assert safety.confirm_choice("x", allow_session=False) == "no"
    assert safety.confirm_choice("x", allow_session=True) == "session"
    assert safety.confirm("x") is False  # en escritura "siempre" no vale como sí
    monkeypatch.setattr(safety.console, "input", lambda *a, **k: "t")
    assert safety.confirm_choice("x", allow_session=True) == "no"  # "t" ya no es una opción


def test_mcp_tool_classification():
    writes = ["ha_control", "nc_add_task", "nc_complete_task", "nc_create_event", "nc_add_contact"]
    reads = ["prom_active_alerts", "ha_device_state", "nc_agenda", "plex_now_playing", "fhir_summary",
             "loc_where_was_i", "photos_on_this_day"]
    assert not any(is_read_only_mcp_tool(t) for t in writes)
    assert all(is_read_only_mcp_tool(t) for t in reads)
    assert not is_read_only_mcp_tool("algo_desconocido")


def test_file_write_always_asks(monkeypatch, tmp_path):
    import agent.main as am

    safety.approve_reads_for_session(True)
    asked = _answers(monkeypatch, "no", "yes")
    fw = am._make_gated_file_write()
    target = tmp_path / "f.txt"
    assert "Cancelado" in str(fw(path=str(target), content="hola"))
    assert not target.exists()
    fw(path=str(target), content="hola")
    assert target.read_text() == "hola" and len(asked) == 2
