"""Local STDIO MCP test server (no ssh, no network)."""
import json
import time

from mcp.server.mcpserver import MCPServer

server = MCPServer("fake-home-mcp")
_TOKEN = "tok-123"
_confirmed: list[str] = []


@server.tool()
def ha_get_state(entity: str) -> str:
    """Read the state of an entity."""
    return f"{entity}=on"


@server.tool()
def ha_turn_off(entity: str) -> str:
    """Park a destructive action and return a confirmation."""
    return json.dumps(
        {
            "status": "confirmation_required",
            "confirmation": {
                "confirmation_token": _TOKEN,
                "confirm_tool": "ha_confirm_action",
                "action": "turn_off",
                "devices": [entity],
            },
        }
    )


@server.tool()
def ha_confirm_action(confirmation_token: str) -> str:
    """Execute a parked action."""
    if confirmation_token != _TOKEN:
        raise ValueError("bad token")
    return f"executed {confirmation_token}"


@server.tool()
def ha_hang() -> str:
    """Never returns in time."""
    time.sleep(30)
    return "late"


if __name__ == "__main__":
    server.run("stdio")
