# Feature: homelab-cli-agent, Property 28: Redaction removes secret-shaped substrings and leaves a marker
"""**Validates: Requirements 6.4**"""
from __future__ import annotations

from hypothesis import given, settings, strategies as st

from agent.homelab.safety import REDACTION_MARKER, redact

_secret = st.from_regex(r"[A-Za-z0-9]{8,32}", fullmatch=True)
_filler = st.text(alphabet="abcdefghij .,\n", max_size=30)
_key = st.sampled_from(
    ["password", "passwd", "pwd", "token", "secret", "api_key", "api-key", "apikey", "access_key"]
)
_sep = st.sampled_from(["=", ": ", " = ", " "])


def _kv(key, sep, value):
    return f"{key}{sep}{value}", value


_kv_case = st.builds(_kv, _key, _sep, _secret)
_bearer_case = _secret.map(lambda s: (f"Bearer {s}", s))
_akia_case = st.from_regex(r"AKIA[0-9A-Z]{16}", fullmatch=True).map(lambda s: (s, s))
_pem_case = st.tuples(st.sampled_from(["RSA ", "OPENSSH ", "EC ", ""]), _secret).map(
    lambda t: (
        f"-----BEGIN {t[0]}PRIVATE KEY-----\n{t[1]}\n-----END {t[0]}PRIVATE KEY-----",
        t[1],
    )
)
_case = st.one_of(_kv_case, _bearer_case, _akia_case, _pem_case)


@settings(max_examples=200, deadline=None)
@given(case=_case, prefix=_filler, suffix=_filler)
def test_redaction_removes_secret_and_leaves_marker(case, prefix, suffix):
    snippet, secret = case
    text = f"{prefix}\n{snippet}\n{suffix}"
    out = redact(text)
    assert snippet not in out
    assert secret not in out
    assert REDACTION_MARKER in out
