"""The web server: the data API the canvas uses, admin, agent and lane endpoints."""
import os
import re
import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from chassis_app import ai, auth, db, lanes, store, webauth
from chassis_app.webauth import COOKIE, ApiError, body

WEB_DIR = Path(__file__).resolve().parent.parent / "web" / "dist"
RELEASE = Path(__file__).resolve().parent.parent.name  # in prod this is the release folder's name
SERVER_ONLY = {"runs", "builder_messages"}  # written by the server, never straight from a browser
ADMIN_ONLY = {"settings"}


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "person"


def ensure_person_card(connection, account_id, *, name, email, role_label):
    """Give an account an entry in the People list, so comments and history show a real name."""
    for doc in store.list_docs(connection, "users"):
        if email and (doc["data"].get("email") or "").lower() == email.lower():
            person_id = doc["id"]
            break
    else:
        person_id = "user-" + _slug(name)
        taken = {doc["id"] for doc in store.list_docs(connection, "users")}
        while person_id in taken:
            person_id = "user-" + _slug(name) + "-" + secrets.token_hex(2)
        store.put(connection, "users", person_id, {"name": name, "email": email, "role": role_label}, store.SYSTEM)
    with db.write(connection):
        connection.execute("UPDATE accounts SET person_id = ? WHERE id = ?", (person_id, account_id))
    return person_id


def create_app(db_file=None, web_dir=None):
    web_dir = Path(web_dir or os.environ.get("CHASSIS_WEB_DIR") or WEB_DIR)
    connection = db.connect(db_file)
    db.init(connection)
    app = FastAPI(title="Chassis", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.connection = connection
    app.state.lane_transport = None  # tests put a stand-in engine here
    who_is = webauth.install(app, connection, web_dir, extra_session=lambda: {"ai": ai.configured()})
    account, person, admin, agent = who_is.account, who_is.person, who_is.admin, who_is.agent

    def may_write(collection, who, doc_id=None, deleting=False):
        if collection in SERVER_ONLY:
            raise ApiError(403, "forbidden", "That is written by Chassis itself.")
        if collection in ADMIN_ONLY and who["role"] != "admin":
            raise ApiError(403, "forbidden", "Only an admin can change settings.")
        if collection == "users" and who["role"] != "admin" and (deleting or doc_id != who["person_id"]):
            raise ApiError(403, "forbidden", "You can change your own entry in the People list. An admin changes the others.")

    @app.get("/healthz")
    def healthz():
        connection.execute("SELECT 1").fetchone()
        return {"ok": True, "cards": len(store.list_docs(connection, store.CARDS)), "release": RELEASE}

    # ---- the data API the canvas uses ----
    @app.get("/api/sync")
    def sync(since: int = 0, who=Depends(person)):
        if since <= 0:
            docs = [doc for name in sorted(store.COLLECTIONS) for doc in store.list_docs(connection, name)]
            return {"seq": store.latest_seq(connection), "full": True, "changes": docs}
        return store.changes_since(connection, since) | {"full": False}

    @app.get("/api/docs/{collection}")
    def list_collection(collection: str, include_archived: bool = False, who=Depends(person)):
        return {"docs": store.list_docs(connection, collection, include_archived=include_archived)}

    @app.get("/api/docs/{collection}/{doc_id}")
    def read_doc(collection: str, doc_id: str, who=Depends(person)):
        return store.get(connection, collection, doc_id)

    @app.put("/api/docs/{collection}/{doc_id}")
    async def put_doc(collection: str, doc_id: str, request: Request, who=Depends(person)):
        may_write(collection, who, doc_id)
        data = await body(request)
        if collection == "settings" and doc_id == lanes.SETTINGS_ID:
            data["data"] = lanes.validate(data.get("data") or {})
        if collection == "comments" and isinstance(data.get("data"), dict):
            # The canvas lets a browser pick who it is commenting as. Here the author is always the signed-in person.
            try:
                author = store.get(connection, "comments", doc_id)["data"].get("author")
            except store.NotFound:
                author = auth.actor_for(who).id
            data["data"] = data["data"] | {"author": author}
        return store.put(connection, collection, doc_id, data.get("data"), auth.actor_for(who), expected_version=data.get("expected_version"))

    @app.patch("/api/docs/{collection}/{doc_id}")
    async def patch_doc(collection: str, doc_id: str, request: Request, who=Depends(person)):
        may_write(collection, who, doc_id)
        if collection == "settings":
            raise ApiError(400, "invalid", "Save settings whole, not in parts.")
        data = await body(request)
        if collection == "comments" and isinstance(data.get("changes"), dict):
            data["changes"].pop("author", None)
        return store.patch(connection, collection, doc_id, data.get("changes"), auth.actor_for(who), expected_version=data.get("expected_version"))

    @app.delete("/api/docs/{collection}/{doc_id}")
    def delete_doc(collection: str, doc_id: str, expected_version: int | None = None, who=Depends(person)):
        may_write(collection, who, doc_id, deleting=True)
        return store.delete(connection, collection, doc_id, auth.actor_for(who), expected_version=expected_version)

    @app.post("/api/cards/{card_id}/archive")
    def archive(card_id: str, who=Depends(person)):
        return {"changed": store.set_archived(connection, card_id, True, auth.actor_for(who))}

    @app.post("/api/cards/{card_id}/unarchive")
    def unarchive(card_id: str, who=Depends(person)):
        return {"changed": store.set_archived(connection, card_id, False, auth.actor_for(who))}

    @app.get("/api/search")
    def search(q: str = "", who=Depends(person)):
        return {"hits": store.search_cards(connection, q)}

    @app.get("/api/history")
    def history(collection: str | None = None, id: str | None = None, limit: int = 50, before: int | None = None, who=Depends(person)):
        return {"entries": store.history(connection, collection=collection, doc_id=id, limit=limit, before_seq=before)}

    @app.post("/api/undo")
    async def undo(request: Request, who=Depends(person)):
        data = await body(request)
        if not isinstance(data.get("seq"), int):
            raise ApiError(400, "invalid", "Name the change to undo by its number.")
        return store.undo(connection, data["seq"], auth.actor_for(who))

    # ---- admin: accounts and agent keys ----
    @app.get("/api/admin/accounts")
    def accounts(who=Depends(admin)):
        return {"accounts": auth.list_accounts(connection)}

    @app.post("/api/admin/accounts")
    async def add_account(request: Request, who=Depends(admin)):
        data = await body(request)
        for name in ("name", "email", "role", "password"):
            if not isinstance(data.get(name), str) or not data[name].strip():
                raise ApiError(400, "invalid", f"{name} is required.")
        account_id = auth.create_person(connection, name=data["name"], email=data["email"], role=data["role"], password=data["password"])
        ensure_person_card(connection, account_id, name=data["name"].strip(), email=data["email"].strip().lower(), role_label="Member")
        return {"id": account_id}

    @app.post("/api/admin/accounts/{account_id}/password")
    async def reset_password(account_id: str, request: Request, who=Depends(admin)):
        auth.set_password(connection, account_id, (await body(request)).get("password"))
        return {"ok": True}

    @app.post("/api/admin/accounts/{account_id}/role")
    async def change_role(account_id: str, request: Request, who=Depends(admin)):
        if account_id == who["id"]:
            raise ApiError(400, "invalid", "Ask another admin to change your own role.")
        auth.set_role(connection, account_id, (await body(request)).get("role"))
        return {"ok": True}

    @app.post("/api/admin/accounts/{account_id}/active")
    async def change_active(account_id: str, request: Request, who=Depends(admin)):
        if account_id == who["id"]:
            raise ApiError(400, "invalid", "You cannot switch off your own account.")
        auth.set_active(connection, account_id, bool((await body(request)).get("active")))
        return {"ok": True}

    @app.post("/api/admin/accounts/{account_id}/two-step-reset")
    def reset_two_step(account_id: str, who=Depends(admin)):
        auth.two_step_off(connection, account_id)
        return {"ok": True}

    @app.post("/api/admin/agents")
    async def add_agent(request: Request, who=Depends(admin)):
        name = (await body(request)).get("name")
        if not isinstance(name, str) or not name.strip():
            raise ApiError(400, "invalid", "name is required.")
        account_id, key = auth.create_agent(connection, name=name)
        ensure_person_card(connection, account_id, name=name.strip(), email=None, role_label="Agent")
        return {"id": account_id, "key": key, "note": "This key is shown once. Store it in the agent's secrets."}

    @app.post("/api/admin/agents/{account_id}/rotate")
    def rotate(account_id: str, who=Depends(admin)):
        return {"id": account_id, "key": auth.rotate_agent_key(connection, account_id)}

    # ---- agents (Hermes): read cards, add notes, nothing else ----
    @app.get("/api/agent/cards")
    def agent_cards(who=Depends(agent)):
        return {"cards": [doc["data"] for doc in store.list_docs(connection, store.CARDS)]}

    @app.get("/api/agent/cards/{card_id}")
    def agent_card(card_id: str, who=Depends(agent)):
        card = store.get(connection, store.CARDS, card_id)["data"]
        notes = [doc["data"] for doc in store.list_docs(connection, "comments") if doc["data"].get("card_id") == card_id]
        return {"card": card, "notes": sorted(notes, key=lambda note: note.get("created_at") or "")}

    @app.get("/api/agent/search")
    def agent_search(q: str = "", who=Depends(agent)):
        return {"cards": [doc["data"] for doc in store.search_cards(connection, q)]}

    @app.post("/api/agent/notes")
    async def agent_note(request: Request, who=Depends(agent)):
        data = await body(request)
        text, card_id = data.get("text"), data.get("card_id")
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise ApiError(400, "invalid", "A note needs 1 to 8,000 characters of text.")
        store.get(connection, store.CARDS, card_id if isinstance(card_id, str) else "")
        actor = auth.actor_for(who)
        note_id = "comment-" + secrets.token_hex(8)
        saved = store.put(connection, "comments", note_id,
                          {"card_id": card_id, "author": actor.id, "text": text.strip(), "mentions": []}, actor)
        return {"note": saved["data"]}

    # ---- Homer chat ----
    @app.post("/api/ai/sample")
    async def sample(request: Request, who=Depends(who_is.limited("ai", 20))):
        data = await body(request)
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ApiError(400, "invalid", "Send a prompt.")
        try:
            return {"text": await ai.sample(connection, prompt)}
        except ai.AiUnavailable as exc:
            raise ApiError(503, "ai_unavailable", str(exc))

    # ---- lanes and routing ----
    @app.get("/api/lanes")
    def lane_settings(who=Depends(person)):
        settings = lanes.get_settings(connection)
        keys = {lane["id"]: bool(os.environ.get(lane.get("key_env", ""))) for lane in settings["lanes"] if lane["type"] != "manual"}
        return {"settings": settings, "usage": lanes.usage(connection), "keys_present": keys}

    @app.put("/api/lanes")
    async def save_lanes(request: Request, who=Depends(admin)):
        data = await body(request)
        return {"settings": lanes.save_settings(connection, data.get("settings") or {}, auth.actor_for(who), expected_version=data.get("expected_version"))}

    @app.post("/api/steps/{step_id}/run")
    async def run_step(step_id: str, request: Request, who=Depends(who_is.limited("ai", 20))):
        card_id = (await body(request)).get("card_id")
        if not isinstance(card_id, str):
            raise ApiError(400, "invalid", "Name the card.")
        return {"run": await lanes.run_step(connection, step_id, card_id, auth.actor_for(who), transport=app.state.lane_transport)}

    @app.post("/api/runs/{run_id}/complete")
    async def complete_run(run_id: str, request: Request, who=Depends(person)):
        return {"run": lanes.complete_handoff(connection, run_id, (await body(request)).get("output"), auth.actor_for(who))}

    # ---- pages ----
    @app.get("/manage")
    def manage_page(request: Request):
        if auth.from_session(connection, request.cookies.get(COOKIE)) is None:
            return RedirectResponse("/login?next=/manage", status_code=303)
        return FileResponse(web_dir / "manage.html")

    @app.get("/")
    def home(request: Request):
        if auth.from_session(connection, request.cookies.get(COOKIE)) is None:
            return RedirectResponse("/login", status_code=303)
        return FileResponse(web_dir / "index.html")

    if (web_dir / "static").is_dir():
        app.mount("/static", StaticFiles(directory=web_dir / "static"), name="static")
    return app


def app_from_env():
    return create_app()
