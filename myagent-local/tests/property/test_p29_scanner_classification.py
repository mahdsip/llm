# Feature: homelab-cli-agent, Property 29: The secret scanner separates secret-bearing text from allow-listed-only text
"""**Validates: Requirements 7.4, 7.5**"""
from hypothesis import given, settings, strategies as st

from agent.homelab.git_secrets import scan_text

_label = st.from_regex(r"[a-z][a-z0-9-]{0,10}", fullmatch=True)
_local_host = st.builds(lambda parts: ".".join(parts) + ".local", st.lists(_label, min_size=1, max_size=3))
_placeholder = st.sampled_from(["<redacted>", "example", "placeholder", "changeme", "your-value-here", "TODO"])
_clean_token = st.one_of(_local_host, _placeholder)
_clean_line = st.lists(_clean_token, min_size=0, max_size=5).map(" ".join)
_clean_text = st.lists(_clean_line, min_size=0, max_size=6).map("\n".join)

_octet = st.integers(0, 255).map(str)
_hex2 = st.from_regex(r"[0-9A-Fa-f]{2}", fullmatch=True)
_ident = st.from_regex(r"[A-Za-z0-9]{1,12}", fullmatch=True)

_secret = st.one_of(
    st.from_regex(r"AKIA[0-9A-Z]{16}", fullmatch=True),
    st.just("-----BEGIN OPENSSH PRIVATE KEY-----"),
    _ident.map(lambda v: f"password={v}"),
    _ident.map(lambda v: f"secret_key={v}"),
    st.lists(_octet, min_size=4, max_size=4).map(".".join),
    st.tuples(st.lists(_hex2, min_size=6, max_size=6), st.sampled_from([":", "-"])).map(lambda t: t[1].join(t[0])),
)


@settings(max_examples=200, deadline=None)
@given(text=_clean_text)
def test_allow_listed_only_text_has_no_findings(text):
    assert scan_text(text, "f.txt") == []


@settings(max_examples=200, deadline=None)
@given(before=_clean_text, secret=_secret, after=_clean_text)
def test_text_with_secret_has_findings(before, secret, after):
    text = f"{before}\n{secret}\n{after}"
    findings = scan_text(text, "f.txt")
    assert findings
    assert before.count("\n") + 2 in {f.line_number for f in findings}
