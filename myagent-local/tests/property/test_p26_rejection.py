# Feature: homelab-cli-agent, Property 26: Rejecting a confirmation always prevents execution
"""**Validates: Requirements 6.2**"""
from __future__ import annotations

from hypothesis import given, settings, strategies as st

from agent.homelab import safety
from agent.homelab.safety import REJECTION_MESSAGE, gate

_text = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=60)
_DESTRUCTIVE = ["rm -rf /tmp/x", "reboot", "mkfs.ext4 /dev/sda1", "passwd bob"]
_commands = st.one_of(_text, st.sampled_from(_DESTRUCTIVE))
_declines = st.sampled_from(["", "n", "no", "N", "x", "quizá", "  ", "yess"])


def _guarded_run(target, command, runner, **kw):
    """Mimics tool wiring: execute only when gate() returns None."""
    rejection = gate(target, command, **kw)
    if rejection is not None:
        return rejection
    return runner(command)


@settings(max_examples=150, deadline=None)
@given(target=_text, command=_commands, safe_mode=st.booleans())
def test_declined_confirmation_runs_nothing(target, command, safe_mode):
    calls = []
    prompts = []

    def decline(prompt):
        prompts.append(prompt)
        return False

    destructive = safety.is_destructive(command)
    result = _guarded_run(
        target, command, lambda c: calls.append(c) or "ran", safe_mode=safe_mode, confirm_fn=decline
    )
    if safe_mode or destructive:
        assert calls == []
        assert result == REJECTION_MESSAGE
        assert len(prompts) == 1
    else:
        assert calls == [command]


@settings(max_examples=100, deadline=None)
@given(target=_text, command=_commands, answer=_declines)
def test_non_affirmative_answer_is_rejection(target, command, answer):
    calls = []
    orig = safety.console.input
    safety.console.input = lambda *a, **k: answer
    try:
        result = _guarded_run(
            target, command, lambda c: calls.append(c) or "ran", safe_mode=True
        )
    finally:
        safety.console.input = orig
    assert calls == []
    assert result == REJECTION_MESSAGE
