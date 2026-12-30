"""Homer's answers. Calls the Claude API with a key from the environment, under a monthly cap."""
import os
from datetime import datetime, timezone

import httpx

from chassis_app.db import write

API_URL = "https://api.anthropic.com/v1/messages"


class AiUnavailable(Exception):
    pass


def configured():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _month():
    return datetime.now(timezone.utc).strftime("%Y-%m")


def usage(connection):
    row = connection.execute("SELECT * FROM ai_usage WHERE month = ?", (_month(),)).fetchone()
    return {"month": _month(), "calls": row["calls"] if row else 0, "input_tokens": row["input_tokens"] if row else 0,
            "output_tokens": row["output_tokens"] if row else 0}


async def sample(connection, prompt, *, transport=None):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise AiUnavailable("No AI key is set on this server.")
    cap = int(os.environ.get("CHASSIS_AI_MONTHLY_CALLS", "2000"))
    if usage(connection)["calls"] >= cap:
        raise AiUnavailable("This month's AI call limit has been reached.")
    payload = {"model": os.environ.get("CHASSIS_AI_MODEL", "claude-sonnet-5-6"),
               "max_tokens": int(os.environ.get("CHASSIS_AI_MAX_TOKENS", "1500")),
               "messages": [{"role": "user", "content": prompt}]}
    try:
        async with httpx.AsyncClient(timeout=90, transport=transport) as client:
            reply = await client.post(API_URL, json=payload, headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
    except httpx.HTTPError as exc:
        raise AiUnavailable("The AI service could not be reached.") from exc
    if reply.status_code >= 400:
        raise AiUnavailable(f"The AI service refused the request ({reply.status_code}).")
    data = reply.json()
    text = "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text")
    spent = data.get("usage", {})
    with write(connection):
        connection.execute(
            "INSERT INTO ai_usage (month, calls, input_tokens, output_tokens) VALUES (?, 1, ?, ?) "
            "ON CONFLICT (month) DO UPDATE SET calls = calls + 1, input_tokens = input_tokens + excluded.input_tokens, "
            "output_tokens = output_tokens + excluded.output_tokens",
            (_month(), int(spent.get("input_tokens", 0)), int(spent.get("output_tokens", 0))))
    return text
