"""Lanes and routing: which engine runs each workflow step.

A lane is one engine: Claude, another model reached over an API, or a manual handoff to a
tool with no API (a person runs it and pastes the result back). Every step has a default
lane. Up to three rules can override it:

  downshift    once this month's use passes a share of the cap, send everything to a cheaper lane
  short_input  short inputs go to a cheaper lane
  escalate     a failed or unsure result is tried again on a stronger lane

Settings live in the store (collection "settings", item "lanes"), so every change is in the
history. Keys never live in settings: a lane names the environment variable that holds its key.
"""
import os
import re
import secrets
from urllib.parse import urlsplit
from datetime import datetime, timezone

import httpx

from chassis_app import store
from chassis_app.db import write

SETTINGS_ID = "lanes"
ROUTER = store.Actor("user-chassis", "Chassis", "system")
UNSURE = "UNSURE"
LANE_TYPES = {"anthropic", "openai", "manual"}

DEFAULTS = {
    "lanes": [{"id": "claude", "name": "Claude", "type": "anthropic", "model": "claude-sonnet-5-6", "key_env": "ANTHROPIC_API_KEY"}],
    "steps": {"summarize_notes": {"name": "Summarize a card's notes", "default_lane": "claude",
                                  "prompt": "Summarize this card in three short bullet points for a busy owner. "
                                            f"If there is not enough to go on, reply with the single word {UNSURE}.\n\n{{card}}"}},
    "rules": {"downshift": {"on": False, "percent": 80, "lane": ""},
              "short_input": {"on": False, "max_chars": 600, "lane": ""},
              "escalate": {"on": False, "lane": ""}},
    "monthly_token_cap": 0,
    "handoff_webhook": "",
}


class LaneError(store.StoreError):
    pass


def allowed_keys():
    """Which server settings a lane may use as its key, and the one service each may be sent to.

    Set on the server, never in the app:
        CHASSIS_LANE_KEYS=XAI_API_KEY=api.x.ai,OPENAI_API_KEY=api.openai.com
    ANTHROPIC_API_KEY=api.anthropic.com is always allowed. Without an entry here, a lane
    cannot read a setting at all, and a key is never sent to any other address.
    """
    allowed = {"ANTHROPIC_API_KEY": "api.anthropic.com"}
    for pair in os.environ.get("CHASSIS_LANE_KEYS", "").split(","):
        name, _, host = pair.strip().partition("=")
        if re.match(r"^[A-Z][A-Z0-9_]{2,60}$", name) and host.strip():
            allowed[name] = host.strip().lower()
    return allowed


def lane_host(lane):
    base = lane.get("base_url") or ("https://api.anthropic.com" if lane["type"] == "anthropic" else "")
    try:
        parts = urlsplit(base)
        return (parts.hostname or "").lower() + (f":{parts.port}" if parts.port else "")
    except ValueError:
        raise LaneError(f"Lane {lane.get('id')}: that address is not valid.")


def check_key_destination(lane):
    """Refuse to use a key the server has not listed, or to send it anywhere but its own service."""
    host = allowed_keys().get(lane.get("key_env"))
    if host is None:
        raise LaneError(f"Lane {lane['id']}: the server has not listed {lane.get('key_env')} as a lane key (CHASSIS_LANE_KEYS).")
    if lane_host(lane) != host:
        raise LaneError(f"Lane {lane['id']}: the key {lane['key_env']} may only be sent to {host}.")
    try:
        address = urlsplit(lane.get("base_url") or "https://api.anthropic.com")
    except ValueError:
        raise LaneError(f"Lane {lane.get('id')}: that address is not valid.")
    if address.scheme != "https" and address.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise LaneError(f"Lane {lane['id']}: a key is only sent over https.")


def month():
    return datetime.now(timezone.utc).strftime("%Y-%m")


def get_settings(connection):
    try:
        data = store.get(connection, "settings", SETTINGS_ID)["data"]
    except store.NotFound:
        return DEFAULTS | {"version": 0}
    return {key: data.get(key, DEFAULTS[key]) for key in DEFAULTS} | {"version": data.get("version", 0)}


def validate(settings):
    """Check settings before they are saved. Settings of the wrong shape are a plain refusal, never a crash."""
    try:
        return _validate(settings)
    except LaneError:
        raise
    except (TypeError, AttributeError, KeyError, ValueError, IndexError) as exc:
        raise LaneError("Those lane settings are not in the right shape.") from exc


def _validate(settings):
    """Check settings before they are saved, and return a clean copy."""
    lanes, seen = [], set()
    for lane in settings.get("lanes") or []:
        lane_id = str(lane.get("id") or "")
        if not re.match(r"^[a-z][a-z0-9_-]{0,39}$", lane_id) or lane_id in seen:
            raise LaneError("Each lane needs its own short lowercase id.")
        if lane.get("type") not in LANE_TYPES:
            raise LaneError(f"Lane {lane_id}: type is one of anthropic, openai or manual.")
        clean = {"id": lane_id, "name": str(lane.get("name") or lane_id)[:60], "type": lane["type"]}
        if lane["type"] != "manual":
            if not lane.get("model") or not re.match(r"^[A-Z][A-Z0-9_]{2,60}$", str(lane.get("key_env") or "")):
                raise LaneError(f"Lane {lane_id}: an API lane needs a model and the name of the environment variable that holds its key.")
            clean |= {"model": str(lane["model"])[:80], "key_env": lane["key_env"]}
            base = str(lane.get("base_url") or "").rstrip("/")
            if lane["type"] == "openai" and not base.startswith(("https://", "http://127.0.0.1", "http://localhost")):
                raise LaneError(f"Lane {lane_id}: give the service's https address.")
            if base:
                clean["base_url"] = base
            check_key_destination(clean)
        else:
            clean["instructions"] = str(lane.get("instructions") or "")[:500]
        seen.add(lane_id)
        lanes.append(clean)
    if not lanes:
        raise LaneError("Keep at least one lane.")
    steps = {}
    for step_id, step in (settings.get("steps") or {}).items():
        if not re.match(r"^[a-z][a-z0-9_]{0,39}$", step_id):
            raise LaneError("Step ids are short lowercase words.")
        if step.get("default_lane") not in seen:
            raise LaneError(f"Step {step_id}: pick a default lane that exists.")
        prompt = str(step.get("prompt") or "")
        if "{card}" not in prompt:
            raise LaneError(f"Step {step_id}: the prompt must contain {{card}} where the card's content goes.")
        steps[step_id] = {"name": str(step.get("name") or step_id)[:80], "default_lane": step["default_lane"], "prompt": prompt[:4000]}
    if not steps:
        raise LaneError("Keep at least one step.")
    given, rules = settings.get("rules") or {}, {}
    for name, default in DEFAULTS["rules"].items():
        rule = dict(default) | {k: v for k, v in (given.get(name) or {}).items() if k in default}
        rule["on"] = bool(rule["on"])
        if rule["on"] and rule["lane"] not in seen:
            raise LaneError(f"Rule {name}: pick a lane that exists.")
        if name == "downshift" and not 1 <= int(rule["percent"]) <= 100:
            raise LaneError("Downshift: the share is between 1 and 100.")
        if name == "short_input" and not 1 <= int(rule["max_chars"]) <= 100000:
            raise LaneError("Short input: set a length between 1 and 100,000 characters.")
        rules[name] = rule
    cap = int(settings.get("monthly_token_cap") or 0)
    if cap < 0:
        raise LaneError("The monthly cap cannot be negative.")
    if rules["downshift"]["on"] and cap == 0:
        raise LaneError("Downshift needs a monthly cap to measure against.")
    webhook = str(settings.get("handoff_webhook") or "")
    if webhook and not webhook.startswith("https://"):
        raise LaneError("The handoff alert address must start with https://")
    return {"lanes": lanes, "steps": steps, "rules": rules, "monthly_token_cap": cap, "handoff_webhook": webhook}


def save_settings(connection, settings, actor, *, expected_version=None):
    clean = validate(settings)
    return store.put(connection, "settings", SETTINGS_ID, clean, actor, expected_version=expected_version)["data"]


def usage(connection):
    rows = connection.execute("SELECT * FROM lane_usage WHERE month = ?", (month(),)).fetchall()
    per_lane = {row["lane"]: {"calls": row["calls"], "input_tokens": row["input_tokens"], "output_tokens": row["output_tokens"]} for row in rows}
    return {"month": month(), "lanes": per_lane, "tokens": sum(v["input_tokens"] + v["output_tokens"] for v in per_lane.values())}


def _count(connection, lane_id, tokens_in, tokens_out):
    with write(connection):
        connection.execute(
            "INSERT INTO lane_usage (month, lane, calls, input_tokens, output_tokens) VALUES (?, ?, 1, ?, ?) "
            "ON CONFLICT (month, lane) DO UPDATE SET calls = calls + 1, input_tokens = input_tokens + excluded.input_tokens, "
            "output_tokens = output_tokens + excluded.output_tokens", (month(), lane_id, int(tokens_in), int(tokens_out)))


def choose_lane(settings, step_id, input_text, used_tokens):
    """Pick the lane for a step and say why, in words a person can read."""
    step, rules, cap = settings["steps"][step_id], settings["rules"], settings["monthly_token_cap"]
    if rules["downshift"]["on"] and cap and used_tokens * 100 >= cap * int(rules["downshift"]["percent"]):
        return rules["downshift"]["lane"], f"This month's use passed {rules['downshift']['percent']}% of the cap."
    if rules["short_input"]["on"] and len(input_text) <= int(rules["short_input"]["max_chars"]):
        return rules["short_input"]["lane"], f"The input is short ({len(input_text)} characters)."
    return step["default_lane"], "Default lane for this step."


async def call_lane(lane, prompt, *, transport=None):
    """Send a prompt to an API lane. Returns (text, input tokens, output tokens)."""
    check_key_destination(lane)   # checked again at the moment of use, in case the server's list changed
    key = os.environ.get(lane["key_env"])
    if not key:
        raise LaneError(f"No key is set for the {lane['name']} lane.")
    async with httpx.AsyncClient(timeout=120, transport=transport) as client:
        if lane["type"] == "anthropic":
            reply = await client.post((lane.get("base_url") or "https://api.anthropic.com") + "/v1/messages",
                                      headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
                                      json={"model": lane["model"], "max_tokens": 1500, "messages": [{"role": "user", "content": prompt}]})
            reply.raise_for_status()
            data = reply.json()
            text = "".join(part.get("text", "") for part in data.get("content", []) if part.get("type") == "text")
            spent = data.get("usage", {})
            return text, spent.get("input_tokens", 0), spent.get("output_tokens", 0)
        reply = await client.post(lane["base_url"] + "/chat/completions", headers={"Authorization": f"Bearer {key}"},
                                  json={"model": lane["model"], "messages": [{"role": "user", "content": prompt}]})
        reply.raise_for_status()
        data = reply.json()
        spent = data.get("usage", {})
        return data["choices"][0]["message"]["content"] or "", spent.get("prompt_tokens", 0), spent.get("completion_tokens", 0)


def _card_text(connection, card_id):
    card = store.get(connection, store.CARDS, card_id)["data"]
    lines = [f"Title: {card.get('title', '')}", f"Kind: {card.get('type', '')}"]
    for label, key in (("Status", "status"), ("Next step", "next_step"), ("Owner", "owner"), ("Due", "due_at"), ("Notes", "notes"), ("Details", "body")):
        if card.get(key):
            lines.append(f"{label}: {card[key]}")
    if card.get("tags"):
        lines.append("Tags: " + ", ".join(card["tags"]))
    comments = [doc["data"] for doc in store.list_docs(connection, "comments") if doc["data"].get("card_id") == card_id]
    for comment in sorted(comments, key=lambda c: c.get("created_at") or "")[-20:]:
        lines.append(f"Comment: {comment.get('text', '')}")
    return card, "\n".join(lines)


def _ensure_router_person(connection):
    try:
        store.get(connection, "users", ROUTER.id)
    except store.NotFound:
        store.put(connection, "users", ROUTER.id, {"name": "Chassis", "email": None, "role": "System"}, store.SYSTEM)


def _post_result(connection, run, lane_name):
    """Put the result on the card as a comment that names the step and the lane that ran it."""
    _ensure_router_person(connection)
    text = f"[{run['step_name']} · lane: {lane_name}]\n{run['output']}"
    store.put(connection, "comments", "comment-" + secrets.token_hex(8),
              {"card_id": run["card_id"], "author": ROUTER.id, "text": text[:8000], "mentions": []}, ROUTER)


async def run_step(connection, step_id, card_id, actor, *, transport=None):
    """Run one step on one card: pick the lane, call it, escalate if the rule says so, record everything."""
    settings = get_settings(connection)
    if step_id not in settings["steps"]:
        raise store.NotFound("No such step.")
    lanes = {lane["id"]: lane for lane in settings["lanes"]}
    step = settings["steps"][step_id]
    card, card_text = _card_text(connection, card_id)
    prompt = step["prompt"].replace("{card}", card_text)
    lane_id, reason = choose_lane(settings, step_id, card_text, usage(connection)["tokens"])
    run_id = "run-" + secrets.token_hex(8)
    run = {"step": step_id, "step_name": step["name"], "card_id": card_id, "card_title": card.get("title", ""), "lane": lane_id,
           "lane_name": lanes[lane_id]["name"], "reason": reason, "status": "running", "output": "", "tried": [],
           "input_chars": len(card_text), "requested_by": actor.name}

    queue = [lane_id]
    escalate = settings["rules"]["escalate"]
    while queue:
        current = lanes[queue.pop(0)]
        run |= {"lane": current["id"], "lane_name": current["name"]}
        if current["type"] == "manual":
            run |= {"status": "waiting", "prompt": prompt, "instructions": current.get("instructions", "")}
            run["tried"].append({"lane": current["id"], "result": "handed off"})
            saved = store.put(connection, "runs", run_id, run, ROUTER)["data"]
            await _alert(settings, saved, transport)
            return saved
        try:
            text, tokens_in, tokens_out = await call_lane(current, prompt, transport=transport)
            _count(connection, current["id"], tokens_in, tokens_out)
            unsure = not text.strip() or text.strip().upper().startswith(UNSURE)
            run["tried"].append({"lane": current["id"], "result": "unsure" if unsure else "answered", "tokens": tokens_in + tokens_out})
            failed = unsure
        except (httpx.HTTPError, LaneError, KeyError, ValueError) as exc:
            text, failed = "", True
            run["tried"].append({"lane": current["id"], "result": "failed", "error": str(exc)[:200]})
        if failed and escalate["on"] and escalate["lane"] != current["id"] and escalate["lane"] not in [t["lane"] for t in run["tried"]]:
            queue.append(escalate["lane"])
            run["reason"] += f" The {current['name']} lane {run['tried'][-1]['result']}, so it went up to {lanes[escalate['lane']]['name']}."
            continue
        if failed:
            run |= {"status": "failed", "output": text}
        else:
            run |= {"status": "done", "output": text.strip()}
    saved = store.put(connection, "runs", run_id, run, ROUTER)["data"]
    if saved["status"] == "done":
        _post_result(connection, saved, saved["lane_name"])
    return saved


async def _alert(settings, run, transport):
    """Tell an automation (for example n8n) that a person needs to run a manual step."""
    if not settings["handoff_webhook"]:
        return
    try:
        async with httpx.AsyncClient(timeout=10, transport=transport) as client:
            await client.post(settings["handoff_webhook"], json={"run_id": run["id"], "step": run["step_name"], "lane": run["lane_name"],
                                                                 "card": run["card_title"], "instructions": run.get("instructions", "")})
    except httpx.HTTPError:
        pass  # the handoff still waits in Chassis; the alert is a convenience


def complete_handoff(connection, run_id, output, actor):
    """A person pastes back the result of a manual step."""
    run = store.get(connection, "runs", run_id)["data"]
    if run.get("status") != "waiting":
        raise store.Conflict("That step is not waiting for a result.")
    if not isinstance(output, str) or not output.strip():
        raise store.StoreError("Paste the result first.")
    saved = store.patch(connection, "runs", run_id, {"status": "done", "output": output.strip()[:20000], "completed_by": actor.name}, ROUTER)["data"]
    _post_result(connection, saved, saved["lane_name"])
    return saved
