"""Strands tool wrappers for MCP tools (Requirements 5.6, 5.8, 5.12, 5.13, 5.14, 5.17).

Each exposed MCP tool becomes a Strands tool. A call goes through
`safety.gate`, is forwarded by `MCPClientManager.call_tool`, and, when the
result is a Parked_Action, the details are shown in the terminal and the user
is asked. Only after a terminal "yes" does this module call
`MCPClientManager.confirm_parked_action`. The LLM never sees the confirmation
token or the confirm tool name, and confirm tools are never wrapped.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable

from strands.tools.tools import PythonAgentTool
from strands.types.tools import AgentTool

from . import safety
from .mcp_client import CONFIRM_SUFFIX, MCPClientManager, ToolSpec, is_confirm_tool

ConfirmFn = Callable[[str], bool]

PARKED_REJECTED_MESSAGE = "[Cancelado por el usuario] La acción pendiente no se ejecutó."
PARKED_DONE_PREFIX = "Acción confirmada por el usuario en el terminal."
_NAME_RE = re.compile(r"[^A-Za-z0-9_-]")


# Verbos que indican que una herramienta MCP modifica algo. Ante la duda, escritura.
_MCP_WRITE_VERB = re.compile(
    r"(^|_)(control|add|create|complete|delete|remove|update|set|send|write|post|put|"
    r"edit|move|rename|toggle|turn|start|stop|restart|run|exec|play|pause|upload|import|confirm)(_|$)"
)
_MCP_READ_VERB = re.compile(
    r"(^|_)(list|get|search|state|status|history|overview|summary|agenda|tasks|calendars|find|"
    r"was|where|recently|continue|watch|now|on|albums|people|observations|conditions|"
    r"medications|allergies|immunizations|reports|documents|patients|active|chargers|runs|trips?|metric|devices?)(_|$)"
)


def is_read_only_mcp_tool(tool_name: str) -> bool:
    """True si la herramienta solo consulta. Ante la duda, False (se pregunta siempre)."""
    name = tool_name.lower()
    return not _MCP_WRITE_VERB.search(name) and bool(_MCP_READ_VERB.search(name))


def _args_text(args: dict) -> str:
    return json.dumps(args, ensure_ascii=True, sort_keys=True, default=str)


def _audit(alias: str, tool_name: str, args: dict, ok: bool) -> None:
    try:
        safety.append_audit_log(alias, f"mcp {tool_name} {_args_text(args)}", 0 if ok else 1)
    except Exception:  # noqa: BLE001 - auditing must not mask the tool result
        pass


def _parse(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def _sanitized_for_llm(output: str) -> str:
    """Output without the `confirmation` block (token, confirm tool, instructions)."""
    data = _parse(output)
    if isinstance(data, dict) and "confirmation" in data:
        data = {k: v for k, v in data.items() if k != "confirmation"}
        return json.dumps(data, ensure_ascii=False)
    return output


def _parked_prompt(alias: str, tool_name: str, output: str) -> str:
    data = _parse(output)
    conf = data.get("confirmation") if isinstance(data, dict) else None
    details: dict[str, Any] = {}
    if isinstance(conf, dict):
        for key in ("action", "devices", "details"):
            if key in conf:
                details[key] = conf[key]
    shown = _args_text(details) if details else "(sin detalles)"
    return f"Acción pendiente de confirmación en '{alias}' ({tool_name}): {shown}"


def _confirm_tool_for(result_name: str | None, tool_name: str) -> str | None:
    if result_name:
        return result_name
    prefix = tool_name.split("_", 1)[0]
    return f"{prefix}{CONFIRM_SUFFIX}" if "_" in tool_name else None


def run_mcp_tool(
    manager: MCPClientManager,
    alias: str,
    tool_name: str,
    args: dict | None = None,
    confirm_fn: ConfirmFn | None = None,
) -> str:
    """Execute one MCP tool call for the LLM. Never raises; returns text."""
    args = dict(args or {})
    ask = confirm_fn or safety.confirm
    try:
        if is_confirm_tool(tool_name):  # defence in depth; manager also rejects
            return f"[Error] Tool '{tool_name}' is not available to the model"
        rejection = safety.gate(
            alias,
            f"{tool_name} {_args_text(args)}",
            read_only=is_read_only_mcp_tool(tool_name),
            confirm_fn=confirm_fn,
        )
        if rejection is not None:
            return rejection

        result = manager.call_tool(alias, tool_name, args)
        _audit(alias, tool_name, args, result.ok)
        if not result.ok:
            return f"[Error] {safety.redact(result.output)}"
        if not result.is_parked_action:
            return result.output

        # Parked_Action: details to the terminal, decision by the human only.
        prompt = _parked_prompt(alias, tool_name, result.output)
        visible = _sanitized_for_llm(result.output)
        confirm_tool = _confirm_tool_for(result.confirm_tool_name, tool_name)
        if not ask(prompt):
            return f"{PARKED_REJECTED_MESSAGE}\n{visible}"
        if not confirm_tool or not result.action_id:
            return f"[Error] No se pudo confirmar la acción pendiente en '{alias}'\n{visible}"
        confirmed = manager.confirm_parked_action(alias, confirm_tool, result.action_id)
        _audit(alias, f"{tool_name} (confirmed)", args, confirmed.ok)
        if not confirmed.ok:
            return f"[Error] {safety.redact(confirmed.output)}"
        return f"{PARKED_DONE_PREFIX}\n{visible}\n{confirmed.output}"
    except Exception as exc:  # noqa: BLE001
        return f"[Error] {safety.redact(str(exc))}"


def _unique_name(alias: str, spec: ToolSpec, taken: set[str]) -> str:
    name = _NAME_RE.sub("_", spec.name)
    if name in taken:
        name = _NAME_RE.sub("_", f"{alias}_{spec.name}")
    return name


def build_mcp_tools(
    manager: MCPClientManager, confirm_fn: ConfirmFn | None = None
) -> list[AgentTool]:
    """One Strands tool per exposed MCP tool (confirm tools are never listed)."""
    tools: list[AgentTool] = []
    taken: set[str] = set()
    for alias, specs in manager.list_tools().items():
        for spec in specs:
            if is_confirm_tool(spec.name):
                continue
            name = _unique_name(alias, spec, taken)
            taken.add(name)
            schema = spec.input_schema or {"type": "object", "properties": {}}
            tool_spec = {
                "name": name,
                "description": f"[{alias}] {spec.description}".strip(),
                "inputSchema": {"json": schema},
            }

            def func(
                tool_use: dict,
                _alias: str = alias,
                _tool: str = spec.name,
                **_state: Any,
            ) -> dict:
                text = run_mcp_tool(
                    manager, _alias, _tool, tool_use.get("input") or {}, confirm_fn
                )
                return {
                    "toolUseId": tool_use.get("toolUseId", ""),
                    "status": "error" if text.startswith("[Error]") else "success",
                    "content": [{"text": text}],
                }

            tools.append(PythonAgentTool(name, tool_spec, func))  # type: ignore[arg-type]
    return tools
