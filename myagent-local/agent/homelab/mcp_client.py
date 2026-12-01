"""MCP_Client settings and SSH argv construction (Requirement 5).

Task 7.1: MCP_Settings_File load/save and the pure argv builder.
Task 7.2: MCPClientManager (connect, list, call, confirm) with an injectable
transport so tests never start ssh.
"""
from __future__ import annotations

import gc
import json
import logging
import os
import tempfile
import threading
import warnings
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable, Protocol

import yaml

from .models import MCPServerEntry, ToolResult
from .private_config import FILE_MODE, private_config_dir

SETTINGS_FILENAME = "mcp_servers.yml"
DEFAULT_TIMEOUT_SECONDS = 20
_REQUIRED = (
    "alias",
    "hostname",
    "ssh_user",
    "mcp_key_path",
    "known_hosts_path",
    "command",
)


def default_settings_path() -> Path:
    return private_config_dir() / SETTINGS_FILENAME


def _entry_from_mapping(item: object) -> MCPServerEntry:
    if not isinstance(item, dict):
        raise ValueError(f"MCP server entry must be a mapping, got: {type(item).__name__}")
    missing = [f for f in _REQUIRED if f not in item]
    if missing:
        raise ValueError(f"MCP server entry missing fields: {missing}")
    for name in ("alias", "hostname", "ssh_user", "command"):
        if not isinstance(item[name], str) or not item[name].strip():
            raise ValueError(f"MCP server field '{name}' must be a non-empty string")
    timeout = item.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    if timeout is None:
        timeout = DEFAULT_TIMEOUT_SECONDS
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        raise ValueError("MCP server field 'timeout_seconds' must be a positive integer")
    return MCPServerEntry(
        alias=item["alias"],
        hostname=item["hostname"],
        ssh_user=item["ssh_user"],
        mcp_key_path=Path(str(item["mcp_key_path"])).expanduser(),
        known_hosts_path=Path(str(item["known_hosts_path"])).expanduser(),
        command=item["command"],
        timeout_seconds=timeout,
    )


def load_settings(path: Path | None = None) -> list[MCPServerEntry]:
    """Load MCP server entries; a missing or empty file yields an empty list."""
    path = Path(path) if path is not None else default_settings_path()
    if not path.is_file():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if data is None:
        return []
    if not isinstance(data, list):
        raise ValueError(f"{path}: MCP settings must be a YAML list of servers")
    entries = [_entry_from_mapping(item) for item in data]
    aliases = [e.alias for e in entries]
    dupes = sorted({a for a in aliases if aliases.count(a) > 1})
    if dupes:
        raise ValueError(f"{path}: duplicate MCP server aliases: {dupes}")
    return entries


def save_settings(entries: list[MCPServerEntry], path: Path | None = None) -> Path:
    """Write entries as YAML with mode 600 and return the path written."""
    target = Path(path) if path is not None else default_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = [
        {
            "alias": e.alias,
            "hostname": e.hostname,
            "ssh_user": e.ssh_user,
            "mcp_key_path": str(e.mcp_key_path),
            "known_hosts_path": str(e.known_hosts_path),
            "command": e.command,
            "timeout_seconds": e.timeout_seconds,
        }
        for e in entries
    ]
    text = yaml.safe_dump(data, sort_keys=False, default_flow_style=False)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(target, FILE_MODE)
    return target


def build_ssh_argv(entry: MCPServerEntry) -> list[str]:
    """Pure: argv that starts the entry's MCP server over SSH STDIO."""
    return [
        "ssh",
        "-F",
        "none",
        "-i",
        str(entry.mcp_key_path),
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={entry.known_hosts_path}",
        "-o",
        "ServerAliveInterval=30",
        f"{entry.ssh_user}@{entry.hostname}",
        entry.command,
    ]


# --------------------------------------------------------------------------
# Task 7.2: MCPClientManager
# --------------------------------------------------------------------------

logger = logging.getLogger(__name__)

CONFIRM_SUFFIX = "_confirm_action"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str = ""
    input_schema: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RawCallResult:
    is_error: bool
    text: str


class MCPTransport(Protocol):
    """Seam between the manager and an MCP server connection."""

    def start(self) -> None: ...
    def list_tools(self) -> list[ToolSpec]: ...
    def call_tool(self, name: str, args: dict, timeout: float) -> RawCallResult: ...
    def close(self) -> None: ...


TransportFactory = Callable[[MCPServerEntry], MCPTransport]


# Strands schedules a coroutine on an already-closed loop when a failed client
# is stopped; the warning is harmless noise for the user.
warnings.filterwarnings(
    "ignore",
    message=r"coroutine 'MCPClient\.stop\.<locals>\._set_close_event' was never awaited",
    category=RuntimeWarning,
)

_STRANDS_MCP_LOGGER = "strands.tools.mcp.mcp_client"


def _innermost_message(exc: BaseException) -> str:
    """Unwrap ExceptionGroups / chained causes to the deepest short message."""
    seen: set[int] = set()
    while id(exc) not in seen:
        seen.add(id(exc))
        subs = getattr(exc, "exceptions", None)
        if subs:
            exc = subs[0]
        elif exc.__cause__ is not None:
            exc = exc.__cause__
        else:
            break
    text = str(exc).strip()
    return (text.splitlines()[0] if text else type(exc).__name__)


class StrandsTransport:
    """Real transport: Strands MCPClient over stdio_client running the ssh argv."""

    def __init__(self, entry: MCPServerEntry, argv: list[str] | None = None) -> None:
        # `argv` is a test seam (local STDIO server); default is the ssh argv.
        from mcp import StdioServerParameters, stdio_client
        from strands.tools.mcp import MCPClient

        argv = list(argv) if argv is not None else build_ssh_argv(entry)
        params = StdioServerParameters(command=argv[0], args=argv[1:])
        # Capture the subprocess stderr (ssh diagnostics) instead of the terminal.
        self._errlog = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
        self._client = MCPClient(lambda: stdio_client(params, errlog=self._errlog))
        self._counter = 0
        self._closed = False

    def _stderr_reason(self) -> str:
        try:
            self._errlog.flush()
            self._errlog.seek(0)
            for line in self._errlog.read().splitlines():
                if line.strip():
                    return line.strip()
        except (OSError, ValueError):
            pass
        return ""

    def start(self) -> None:
        strands_log = logging.getLogger(_STRANDS_MCP_LOGGER)
        old_level = strands_log.level
        if not logger.isEnabledFor(logging.DEBUG):
            strands_log.setLevel(logging.CRITICAL)  # hide the ExceptionGroup traceback
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                try:
                    self._client.start()
                finally:
                    gc.collect()  # emit any never-awaited warning inside the filter
        except Exception as exc:  # noqa: BLE001
            reason = self._stderr_reason() or _innermost_message(exc)
            logger.debug("MCP client start failed", exc_info=True)
            self.close()
            raise ConnectionError(reason) from None
        finally:
            strands_log.setLevel(old_level)

    def list_tools(self) -> list[ToolSpec]:
        specs: list[ToolSpec] = []
        token: str | None = None
        while True:
            page = self._client.list_tools_sync(pagination_token=token)
            for t in page:
                spec = t.tool_spec
                specs.append(
                    ToolSpec(
                        name=spec["name"],
                        description=spec.get("description", ""),
                        input_schema=spec.get("inputSchema", {}).get("json", {}),
                    )
                )
            token = getattr(page, "pagination_token", None)
            if not token:
                return specs

    def call_tool(self, name: str, args: dict, timeout: float) -> RawCallResult:
        self._counter += 1
        res = self._client.call_tool_sync(
            f"myagent-{self._counter}",
            name,
            args,
            read_timeout_seconds=timedelta(seconds=timeout),
        )
        text = "\n".join(
            c["text"] for c in res.get("content", []) if isinstance(c, dict) and "text" in c
        )
        return RawCallResult(is_error=res.get("status") == "error", text=text)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                self._client.stop(None, None, None)
                gc.collect()  # emit any never-awaited warning inside the filter
        finally:
            self._errlog.close()


def is_confirm_tool(name: str) -> bool:
    return name.endswith(CONFIRM_SUFFIX)


def _error(msg: str) -> ToolResult:
    return ToolResult(ok=False, output=msg if msg.strip() else "unknown error")


def _detect_parked(text: str) -> dict | None:
    """Detect a Parked_Action as emitted by home-mcp (verified against its source).

    The server returns a JSON object with a `confirmation` object holding
    `confirmation_token`, `confirm_tool` (e.g. `ha_confirm_action`), `action`
    and `devices`/`details`. Returns a normalized dict or None.
    """
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    conf = data.get("confirmation")
    if not isinstance(conf, dict) or not isinstance(conf.get("confirmation_token"), str):
        return None
    return {
        "action_id": conf["confirmation_token"],
        "confirm_tool": conf.get("confirm_tool"),
        "confirmation": conf,
    }


class MCPClientManager:
    def __init__(
        self,
        entries: list[MCPServerEntry] | None = None,
        transport_factory: TransportFactory | None = None,
    ) -> None:
        self._entries: dict[str, MCPServerEntry] = {
            e.alias: e for e in (entries if entries is not None else load_settings())
        }
        self._factory: TransportFactory = transport_factory or StrandsTransport
        self._transports: dict[str, MCPTransport] = {}
        self._all_names: dict[str, set[str]] = {}  # includes confirm tools (internal only)
        self._exposed: dict[str, list[ToolSpec]] = {}
        self.failures: dict[str, str] = {}  # alias -> short reason

    @staticmethod
    def load_settings(path: Path | None = None) -> list[MCPServerEntry]:
        return load_settings(path)

    def connect_all(self) -> dict[str, MCPTransport]:
        """Connect every entry; a failing server is skipped with one warning."""
        for alias, entry in self._entries.items():
            if alias in self._transports:
                continue
            transport: MCPTransport | None = None
            try:
                transport = self._factory(entry)
                transport.start()
                specs = transport.list_tools()
            except Exception as exc:  # noqa: BLE001 - isolate per-server failure
                reason = _innermost_message(exc)
                self.failures[alias] = reason
                logger.warning("MCP server '%s' unavailable, continuing without it: %s", alias, reason)
                logger.debug("MCP connection failure detail for '%s'", alias, exc_info=True)
                if transport is not None:
                    try:
                        transport.close()
                    except Exception:  # noqa: BLE001
                        pass
                continue
            self._transports[alias] = transport
            self._all_names[alias] = {s.name for s in specs}
            self._exposed[alias] = [s for s in specs if not is_confirm_tool(s.name)]
        return dict(self._transports)

    def list_tools(self) -> dict[str, list[ToolSpec]]:
        return {alias: list(specs) for alias, specs in self._exposed.items()}

    def _forward(self, alias: str, name: str, args: dict) -> RawCallResult | ToolResult:
        entry = self._entries[alias]
        transport = self._transports[alias]
        timeout = entry.timeout_seconds
        box: dict[str, Any] = {}

        def run() -> None:
            try:
                box["result"] = transport.call_tool(name, args, timeout)
            except Exception as exc:  # noqa: BLE001
                box["error"] = exc

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(timeout)
        if worker.is_alive():
            return _error(f"MCP tool '{name}' on '{alias}' timed out after {timeout}s")
        if "error" in box:
            return _error(f"MCP tool '{name}' on '{alias}' failed: {box['error']}")
        return box["result"]

    def _to_result(self, alias: str, raw: RawCallResult | ToolResult) -> ToolResult:
        if isinstance(raw, ToolResult):
            return raw
        if raw.is_error:
            return _error(raw.text or "tool reported an error")
        parked = _detect_parked(raw.text)
        if parked is not None:
            confirm = parked.get("confirm_tool")
            if not isinstance(confirm, str):
                confirm = None
            return ToolResult(
                ok=True,
                output=raw.text,
                is_parked_action=True,
                confirm_tool_name=confirm,
                action_id=str(parked["action_id"]),
            )
        return ToolResult(ok=True, output=raw.text)

    def call_tool(self, server_alias: str, tool_name: str, args: dict | None = None) -> ToolResult:
        """LLM-reachable entry point: only listed, non-confirm tools are forwarded."""
        if is_confirm_tool(tool_name):
            return _error(f"Tool '{tool_name}' is not available to the model")
        listed = {s.name for s in self._exposed.get(server_alias, [])}
        if tool_name not in listed:
            return _error(f"Unknown tool '{tool_name}' on MCP server '{server_alias}'")
        return self._to_result(server_alias, self._forward(server_alias, tool_name, dict(args or {})))

    def confirm_parked_action(
        self, server_alias: str, confirm_tool_name: str, action_id: str
    ) -> ToolResult:
        """Only path to an Internal_Confirm_Tool; call from the terminal flow only."""
        if not is_confirm_tool(confirm_tool_name):
            return _error(f"'{confirm_tool_name}' is not a confirm tool")
        if confirm_tool_name not in self._all_names.get(server_alias, set()):
            return _error(f"Unknown confirm tool '{confirm_tool_name}' on '{server_alias}'")
        raw = self._forward(server_alias, confirm_tool_name, {"confirmation_token": action_id})
        if isinstance(raw, RawCallResult):
            return ToolResult(ok=not raw.is_error, output=raw.text)
        return raw

    def close(self) -> None:
        for transport in self._transports.values():
            try:
                transport.close()
            except Exception:  # noqa: BLE001
                pass
        self._transports.clear()
