"""The web server: logins, the data API the canvas uses, admin and agent endpoints."""
import os
import re
import secrets
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from chassis_app import ai, auth, db, store

COOKIE = "chassis_session"
WEB_DIR = Path(__file__).resolve().parent.parent / "web" / "dist"
RELEASE = Path(__file__).resolve().parent.parent.name  # in prod this is the release folder's name
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")


class ApiError(Exception):
    def __init__(self, status, code, message, **details):
        self.status, self.code, self.message, self.details = status, code, message, details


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
    secure_cookie = os.environ.get("CHASSIS_INSECURE_COOKIE") != "1"
    app = FastAPI(title="Chassis", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.connection = connection

    @app.exception_handler(ApiError)
    async def api_error(_request, exc):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message, **exc.details}}, status_code=exc.status)

    @app.exception_handler(store.StoreError)
    async def store_error(_request, exc):
        return JSONResponse({"error": {"code": exc.code, "message": str(exc), **exc.details}}, status_code=exc.status)

    @app.exception_handler(auth.AuthError)
    async def auth_error(_request, exc):
        return JSONResponse({"error": {"code": "auth", "message": str(exc)}}, status_code=exc.status)

    @app.middleware("http")
    async def headers(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/") or request.url.path in ("/", "/login"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    def account(request: Request):
        """Who is calling: a signed-in person (cookie) or an agent (key)."""
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            found = auth.from_agent_key(connection, header[7:].strip())
            if found is None:
                raise ApiError(401, "auth", "That agent key is not valid.")
            return found
        found = auth.from_session(connection, request.cookies.get(COOKIE))
        if found is None:
            raise ApiError(401, "auth", "Sign in to continue.")
        who, csrf = found
        if request.method not in ("GET", "HEAD") and not secrets.compare_digest(request.headers.get("x-chassis-csrf", ""), csrf):
            raise ApiError(403, "csrf", "This request did not come from the Chassis page.")
        return who

    def person(who=Depends(account)):
        if who["kind"] != "person":
            raise ApiError(403, "forbidden", "Agents use the agent endpoints only.")
        return who

    def admin(who=Depends(person)):
        if who["role"] != "admin":
            raise ApiError(403, "forbidden", "Only an admin can do that.")
        return who

    def agent(who=Depends(account)):
        if who["kind"] != "agent":
            raise ApiError(403, "forbidden", "This endpoint is for agents.")
        return who

    async def body(request):
        try:
            data = await request.json()
        except Exception:
            raise ApiError(400, "invalid", "Send JSON.")
        if not isinstance(data, dict):
            raise ApiError(400, "invalid", "Send a JSON object.")
        return data

    # ---- sign in ----
    @app.get("/healthz")
    def healthz():
        connection.execute("SELECT 1").fetchone()
        return {"ok": True, "cards": len(store.list_docs(connection, store.CARDS)), "release": RELEASE}

    @app.post("/api/login")
    async def login(request: Request):
        data = await body(request)
        token, csrf, who = auth.login(connection, data.get("email"), data.get("password"))
        response = JSONResponse({"account": who, "csrf": csrf})
        response.set_cookie(COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=secure_cookie, path="/")
        return response

    @app.post("/api/logout")
    def logout(request: Request):
        auth.logout(connection, request.cookies.get(COOKIE))
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.get("/api/session")
    def session(request: Request):
        found = auth.from_session(connection, request.cookies.get(COOKIE))
        if found is None:
            raise ApiError(401, "auth", "Sign in to continue.")
        who, csrf = found
        return {"account": who, "csrf": csrf, "can_write": who["role"] in ("admin", "editor"), "ai": ai.configured()}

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
        data = await body(request)
        return store.put(connection, collection, doc_id, data.get("data"), auth.actor_for(who), expected_version=data.get("expected_version"))

    @app.patch("/api/docs/{collection}/{doc_id}")
    async def patch_doc(collection: str, doc_id: str, request: Request, who=Depends(person)):
        data = await body(request)
        return store.patch(connection, collection, doc_id, data.get("changes"), auth.actor_for(who), expected_version=data.get("expected_version"))

    @app.delete("/api/docs/{collection}/{doc_id}")
    def delete_doc(collection: str, doc_id: str, expected_version: int | None = None, who=Depends(person)):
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
    async def sample(request: Request, who=Depends(person)):
        data = await body(request)
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ApiError(400, "invalid", "Send a prompt.")
        try:
            return {"text": await ai.sample(connection, prompt)}
        except ai.AiUnavailable as exc:
            raise ApiError(503, "ai_unavailable", str(exc))

    # ---- pages ----
    @app.get("/login")
    def login_page():
        return FileResponse(web_dir / "login.html")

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
