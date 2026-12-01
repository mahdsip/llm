"""Secret_Scanner: detect secrets/private data in text, staged changes and git history.

Findings carry only file path, line number and pattern name; the matched
value is never stored or printed (Requirement 7.6).
"""
from __future__ import annotations

import os
import re
import shlex
import stat
import subprocess
import sys
from pathlib import Path
from typing import Iterable

from .models import Finding

SECRET_PATTERNS: dict[str, re.Pattern] = {
    "aws_key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "pem_header": re.compile(r"-----BEGIN"),
    "password_assignment": re.compile(r"(?i)password[\"']?\s*[:=]\s*[\"']?[^\s\"']+"),
    "secret_key_assignment": re.compile(r"(?i)secret_key[\"']?\s*[:=]\s*[\"']?[^\s\"']+"),
    "ipv4": re.compile(r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w.])"),
    "mac_address": re.compile(r"(?<![0-9A-Fa-f:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])"),
}

ALLOWLIST_PATTERNS: list[re.Pattern] = [re.compile(r"\b[\w.-]+\.local\b")]

_HOOK_MARKER = "# myagent secret scanner"


def _blank_allowed(line: str, allowlist: Iterable[str | re.Pattern]) -> str:
    patterns = list(ALLOWLIST_PATTERNS)
    for item in allowlist:
        patterns.append(item if isinstance(item, re.Pattern) else re.compile(re.escape(item)))
    for pat in patterns:
        line = pat.sub(lambda m: " " * len(m.group(0)), line)
    return line


def scan_text(text: str, filename: str, allowlist: Iterable[str | re.Pattern] = ()) -> list[Finding]:
    """Scan text line by line. Allow-listed substrings (`*.local`, user entries) are ignored."""
    allowlist = list(allowlist)
    findings: list[Finding] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        cleaned = _blank_allowed(line, allowlist)
        for name, pat in SECRET_PATTERNS.items():
            if pat.search(cleaned):
                findings.append(Finding(filename, lineno, name))
    return findings


def _git(args: list[str], cwd: Path | None) -> str:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, errors="replace", check=False
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed")
    return proc.stdout


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _scan_diff(diff: str, allowlist: list) -> list[Finding]:
    """Scan added lines of a unified diff (-U0), reporting new-file line numbers."""
    findings: list[Finding] = []
    seen: set[Finding] = set()
    path: str | None = None
    lineno = 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            target = raw[4:]
            path = None if target == "/dev/null" else target[2:] if target.startswith("b/") else target
            continue
        if raw.startswith("--- ") or raw.startswith("diff --git"):
            continue
        m = _HUNK.match(raw)
        if m:
            lineno = int(m.group(1))
            continue
        if path is None:
            continue
        if raw.startswith("+"):
            for f in scan_text(raw[1:], path, allowlist):
                finding = Finding(path, lineno, f.pattern_name)
                if finding not in seen:
                    seen.add(finding)
                    findings.append(finding)
            lineno += 1
    return findings


def scan_staged_changes(repo_root: Path | None = None, allowlist: Iterable[str | re.Pattern] = ()) -> list[Finding]:
    diff = _git(["diff", "--cached", "-U0", "--no-color", "--no-ext-diff", "--diff-filter=ACMR"], repo_root)
    return _scan_diff(diff, list(allowlist))


def scan_history(repo_root: Path | None = None, allowlist: Iterable[str | re.Pattern] = ()) -> list[Finding]:
    try:
        log = _git(["log", "--all", "-p", "-U0", "--no-color", "--no-ext-diff", "--format=format:"], repo_root)
    except RuntimeError:
        return []  # no commits yet
    return _scan_diff(log, list(allowlist))


def install_pre_commit_hook(repo_root: Path) -> None:
    hooks = Path(repo_root) / ".git" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / "pre-commit"
    pkg_parent = Path(__file__).resolve().parents[2]
    hook.write_text(
        "#!/bin/sh\n"
        f"{_HOOK_MARKER}\n"
        f"PYTHONPATH={shlex.quote(str(pkg_parent))}${{PYTHONPATH:+:$PYTHONPATH}} "
        f"exec {shlex.quote(sys.executable)} -m agent.homelab.git_secrets scan-staged\n"
    )
    hook.chmod(hook.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _report(findings: list[Finding]) -> None:
    for f in findings:
        print(f"{f.file_path}:{f.line_number}: {f.pattern_name}")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or args[0] not in ("scan-staged", "scan-history"):
        print("usage: python -m agent.homelab.git_secrets scan-staged|scan-history", file=sys.stderr)
        return 2
    try:
        findings = scan_staged_changes() if args[0] == "scan-staged" else scan_history()
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _report(findings)
    if findings:
        print(f"{len(findings)} potential secret(s) found; commit rejected.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
