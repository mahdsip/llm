# Feature: homelab-cli-agent, Property 30: Findings never include the matched secret value
"""**Validates: Requirements 7.6**"""
from __future__ import annotations

import io
from contextlib import redirect_stdout

from hypothesis import assume, given, settings, strategies as st

from agent.homelab import git_secrets

_alnum_up = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_aws = st.text(alphabet=_alnum_up, min_size=16, max_size=16).map(lambda s: "AKIA" + s)
_value = st.from_regex(r"[A-Za-z0-9]{12,30}", fullmatch=True)
_ipv4 = st.tuples(*[st.integers(0, 255)] * 4).map(lambda t: ".".join(map(str, t)))
_mac = st.lists(st.integers(0, 255), min_size=6, max_size=6).map(
    lambda b: ":".join(f"{x:02x}" for x in b)
)
_filename = st.sampled_from(["a.txt", "dir/config.yml", "notes.md", "x/y/z.env"])
_prefix = st.sampled_from(["", "  ", "# ", "x "])


def _secret_line(kind: str, value: str) -> str:
    return {
        "aws": value,
        "pw": f"password={value}",
        "sk": f"SECRET_KEY: {value}",
        "ip": f"host {value}",
        "mac": f"mac {value}",
    }[kind]


_cases = st.one_of(
    st.tuples(st.just("aws"), _aws),
    st.tuples(st.just("pw"), _value),
    st.tuples(st.just("sk"), _value),
    st.tuples(st.just("ip"), _ipv4),
    st.tuples(st.just("mac"), _mac),
)


@settings(max_examples=100, deadline=None)
@given(case=_cases, filename=_filename, prefix=_prefix, lead=st.integers(0, 3))
def test_findings_never_include_matched_value(case, filename, prefix, lead):
    kind, value = case
    text = "\n" * lead + prefix + _secret_line(kind, value) + "\n"
    findings = git_secrets.scan_text(text, filename)
    assert findings, "secret line should be detected"

    rendered = [repr(f) for f in findings] + [str(f) for f in findings]
    buf = io.StringIO()
    with redirect_stdout(buf):
        git_secrets._report(findings)
    rendered.append(buf.getvalue())

    for f in findings:
        assert f.file_path == filename
        assert f.line_number == lead + 1
        # value must not be hidden in any field
        assert value not in (f.file_path, f.pattern_name)
        assert value not in f.pattern_name
    for out in rendered:
        assert filename in out
        assert str(lead + 1) in out
        assert value not in out
