"""The connector an agent such as Hermes uses: read cards and add notes, nothing else.

It runs as a local program started by the agent and talks to Chassis over HTTP with the
agent's own key, so every note lands in the history under the agent's name.

    CHASSIS_URL=http://127.0.0.1:8800 CHASSIS_AGENT_KEY=chs_... python -m chassis_app.mcp_server
"""
import json
import os

import httpx
try:  # the MCP library renamed this class in its version 2
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:
    from mcp.server.fastmcp import FastMCP as _Server

server = _Server("Chassis")


def _client():
    key = os.environ.get("CHASSIS_AGENT_KEY")
    if not key:
        raise RuntimeError("Set CHASSIS_AGENT_KEY to the agent's key.")
    return httpx.Client(base_url=os.environ.get("CHASSIS_URL", "http://127.0.0.1:8800"),
                        headers={"Authorization": f"Bearer {key}"}, timeout=30)


def _call(method, path, **kwargs):
    with _client() as client:
        reply = client.request(method, path, **kwargs)
    if reply.status_code >= 400:
        try:
            message = reply.json()["error"]["message"]
        except Exception:
            message = reply.text
        raise RuntimeError(f"Chassis refused ({reply.status_code}): {message}")
    return json.dumps(reply.json(), ensure_ascii=False)


@server.tool()
def list_cards() -> str:
    """List every active card: ventures, projects and tasks."""
    return _call("GET", "/api/agent/cards")


@server.tool()
def read_card(card_id: str) -> str:
    """Read one card and the notes on it."""
    return _call("GET", f"/api/agent/cards/{card_id}")


@server.tool()
def search_cards(text: str) -> str:
    """Find cards whose title, next step, notes or tags contain the text."""
    return _call("GET", "/api/agent/search", params={"q": text})


@server.tool()
def add_note(card_id: str, text: str) -> str:
    """Add a note to a card. The note is recorded under this agent's name."""
    return _call("POST", "/api/agent/notes", json={"card_id": card_id, "text": text})


if __name__ == "__main__":
    server.run()
