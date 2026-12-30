"""Prove an agent can use the connector the way Hermes would: start it as a local program,
list its tools, read a card, add a note, and confirm the note is recorded under the agent's name.

    python tests/e2e/agent_connector_check.py
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP))
from chassis_app import auth, db, store  # noqa: E402
from chassis_app.api import ensure_person_card  # noqa: E402

PORT = 8833


async def main():
    folder = Path(tempfile.mkdtemp(prefix="chassis-agent-"))
    db_file = folder / "chassis.db"
    connection = db.connect(db_file)
    db.init(connection)
    store.put(connection, "records", "venture-cedar", {"type": "venture", "title": "Cedar Rentals", "next_step": "Renew the lease"}, store.SYSTEM)
    agent_id, key = auth.create_agent(connection, name="Hermes")
    ensure_person_card(connection, agent_id, name="Hermes", email=None, role_label="Agent")
    env = dict(os.environ, CHASSIS_DB=str(db_file), CHASSIS_INSECURE_COOKIE="1", PYTHONPATH=str(APP))
    server = subprocess.Popen([sys.executable, "-m", "chassis_app.cli", "serve", "--port", str(PORT)], cwd=APP, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                if httpx.get(f"http://127.0.0.1:{PORT}/healthz", trust_env=False).status_code == 200:
                    break
            except Exception:
                time.sleep(0.2)
        params = StdioServerParameters(command=sys.executable, args=["-m", "chassis_app.mcp_server"], cwd=str(APP),
                                       env=dict(env, CHASSIS_URL=f"http://127.0.0.1:{PORT}", CHASSIS_AGENT_KEY=key, NO_PROXY="127.0.0.1,localhost"))
        result = {}
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result["tools"] = sorted(tool.name for tool in (await session.list_tools()).tools)
                cards = json.loads((await session.call_tool("list_cards", {})).content[0].text)
                result["cards_read"] = [c["id"] for c in cards["cards"]]
                found = json.loads((await session.call_tool("search_cards", {"text": "lease"})).content[0].text)
                result["search_found"] = [c["id"] for c in found["cards"]]
                note = await session.call_tool("add_note", {"card_id": "venture-cedar", "text": "Lease renewal is due in March."})
                result["note_added"] = not (getattr(note, "is_error", None) if hasattr(note, "is_error") else note.isError)
                seen = json.loads((await session.call_tool("read_card", {"card_id": "venture-cedar"})).content[0].text)
                result["note_on_card"] = seen["notes"][0]["text"]
                bad = await session.call_tool("add_note", {"card_id": "no-such-card", "text": "x"})
                result["missing_card_refused"] = bool(getattr(bad, "is_error", None) if hasattr(bad, "is_error") else bad.isError)
        entry = store.history(connection, collection="comments", limit=1)[0]
        result["history_actor"] = entry["actor"]["name"] + " (" + entry["actor"]["kind"] + ")"
        print(json.dumps(result, indent=2))
        ok = (result["tools"] == ["add_note", "list_cards", "read_card", "search_cards"] and result["note_added"]
              and result["history_actor"] == "Hermes (agent)" and result["missing_card_refused"])
        return 0 if ok else 1
    finally:
        server.terminate()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
