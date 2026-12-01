# Feature: homelab-cli-agent, Property 32: Steering file installation never overwrites without consent
"""**Validates: Requirements 9.9**"""
import os
import tempfile
from pathlib import Path
from unittest import mock

from hypothesis import given, settings, strategies as st

from agent.homelab.steering import STEERING_TEMPLATE, install_steering_profile

contents = st.text(max_size=200).filter(lambda s: "\r" not in s)


def _setup(tmp: str, content: str) -> Path:
    path = Path(tmp) / ".kiro" / "steering" / "homelab-profile.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(content.encode("utf-8"))
    return path


@settings(max_examples=100, deadline=None)
@given(content=contents)
def test_declined_overwrite_leaves_file_unchanged(content):
    with tempfile.TemporaryDirectory() as tmp:
        with mock.patch.dict(os.environ, {"HOME": tmp}):
            path = _setup(tmp, content)
            before = path.read_bytes()
            prompts = []

            def decline(msg):
                prompts.append(msg)
                return False

            result = install_steering_profile(force=False, confirm_fn=decline)
            assert result == path
            assert path.read_bytes() == before
            assert len(prompts) == 1


@settings(max_examples=100, deadline=None)
@given(content=contents)
def test_consent_or_force_overwrites(content):
    with tempfile.TemporaryDirectory() as tmp:
        with mock.patch.dict(os.environ, {"HOME": tmp}):
            path = _setup(tmp, content)
            install_steering_profile(force=False, confirm_fn=lambda m: True)
            assert path.read_text(encoding="utf-8") == STEERING_TEMPLATE
            path.write_bytes(content.encode("utf-8"))
            install_steering_profile(force=True, confirm_fn=lambda m: False)
            assert path.read_text(encoding="utf-8") == STEERING_TEMPLATE
