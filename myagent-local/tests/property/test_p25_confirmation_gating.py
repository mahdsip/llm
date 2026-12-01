# Feature: homelab-cli-agent, Property 25: Safe mode and destructive commands always gate execution behind confirmation
"""**Validates: Requirements 1.4, 5.17, 6.1**"""
from __future__ import annotations

from hypothesis import given, settings, strategies as st

from agent.homelab import safety

_target = st.text(min_size=1, max_size=20).filter(lambda s: s.strip() != "")
_safe_cmd = st.text(alphabet="abcdefghij -./", min_size=1, max_size=40).filter(
    lambda s: not safety.is_destructive(s)
)
_destructive_cmd = st.sampled_from(
    ["rm -rf /tmp/x", "mkfs.ext4 /dev/sda1", "reboot", "iptables -F", "dd if=/a of=/b", "passwd bob"]
)
_command = st.one_of(_safe_cmd, _destructive_cmd)


@settings(max_examples=200, deadline=None)
@given(
    target=_target,
    command=_command,
    safe_mode=st.booleans(),
    answer=st.booleans(),
)
def test_confirmation_gating(target, command, safe_mode, answer):
    prompts: list[str] = []

    def fake_confirm(text: str) -> bool:
        prompts.append(text)
        return answer

    result = safety.gate(target, command, safe_mode=safe_mode, confirm_fn=fake_confirm)
    destructive = safety.is_destructive(command)

    if safe_mode or destructive:
        assert len(prompts) == 1
        assert target in prompts[0] and command in prompts[0]
        if answer:
            assert result is None
        else:
            assert result == safety.REJECTION_MESSAGE
    else:
        assert prompts == []
        assert result is None
