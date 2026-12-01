"""Shared data models for the homelab package."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PiHost:
    alias: str
    hostname: str
    ssh_user: str
    role: str
    deployment_allowed: bool


@dataclass(frozen=True)
class MCPServerEntry:
    alias: str
    hostname: str
    ssh_user: str
    mcp_key_path: Path
    known_hosts_path: Path
    command: str
    timeout_seconds: int = 20


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    output: str
    exit_code: int | None = None
    is_parked_action: bool = False
    confirm_tool_name: str | None = None
    action_id: str | None = None


@dataclass(frozen=True)
class Finding:
    file_path: str
    line_number: int
    pattern_name: str


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    fix_command: str | None


@dataclass(frozen=True)
class AuditRecord:
    timestamp: str  # ISO 8601
    target: str  # Pi_Host alias or "local"
    command: str  # pre-redacted
    exit_code: int | None
