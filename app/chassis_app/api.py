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
SERVER_ONLY = {"runs"}        # written by the server, never straight from a browser
ADMIN_ONLY = {"settings"}
HIDDEN = {"builder_messages"}  # the builder keeps its chat in its own file; this app never shows or stores it
VERSIONED = {store.CARDS, "settings"}   # a change to these must say which version it started from



def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "person"


def ensure_person_card(connection, account_id, *, name, email, role_label):
    """Give an account its own entry in the People list, so comments and history show a real name.

    An existing entry is reused only if it has that email AND no account is linked to it yet
    (for example a person imported from the Claude canvas). An entry that already belongs to
    someone is never handed to a new account.
    """
    taken = {row["person_id"] for row in connection.execute("SELECT person_id FROM accounts WHERE person_id IS NOT NULL")}
    person_id = None
    for doc in store.list_docs(connection, "users"):
        if email and (doc["data"].get("email") or "").lower() == email.lower() and doc["id"] not in taken:
            person_id = doc["id"]
            break
    if person_id is None:
        person_id = "user-" + _slug(name)
        # Every id ever used counts, including archived and deleted entries, so two logins never share one.
        existing = {row["id"] for row in connection.execute("SELECT id FROM docs WHERE collection = 'users'")} | taken
        while person_id in existing:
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

    restricted = store.is_restricted

    def sealed(who):
        """Ids of cards this person may see nothing about. Admins see everything."""
        return set() if who["role"] == "admin" else store.sealed_cards(connection)

    def may_see(doc, who, hidden=None):
        """Restricted cards go to admins only, and so does everything that hangs off one:
        its comments and its step runs. The builder's chat goes to nobody here."""
        if doc["collection"] in HIDDEN:
            return False
        if who["role"] == "admin":
            return True
        hidden = sealed(who) if hidden is None else hidden
        data = doc.get("data") or {}
        if doc["collection"] == store.CARDS:
            return doc["id"] not in hidden and not restricted(data)
        # everything else (comments, runs, sticky notes, Homer chats and summaries) is only as visible as its card
        return doc["id"] not in hidden and not store.linked_to(data, hidden)

    def visible(collection):
        if collection in HIDDEN:
            raise store.NotFound(f"Unknown collection: {collection}")

    def may_write(collection, who, doc_id=None, *, deleting=False, changes=None):
        """One place decides who may change what. Saving, deleting and undo all come through here."""
        visible(collection)
        admin_role = who["role"] == "admin"
        if collection in SERVER_ONLY:
            raise ApiError(403, "forbidden", "That is written by Chassis itself.")
        if collection in ADMIN_ONLY and not admin_role:
            raise ApiError(403, "forbidden", "Only an admin can change settings.")
        if collection == "users" and not admin_role:
            if deleting or doc_id != who["person_id"]:
                raise ApiError(403, "forbidden", "You can change your own entry in the People list. An admin changes the others.")
            if isinstance(changes, dict) and "email" in changes:
                current = store.get(connection, "users", doc_id)["data"].get("email")
                if changes["email"] != current:
                    raise ApiError(403, "forbidden", "Only an admin can change the email on a People entry.")
            if isinstance(changes, dict) and changes.get("archived"):
                raise ApiError(403, "forbidden", "Only an admin can archive a People entry.")
        if collection == "comments" and not admin_role and doc_id is not None:
            try:
                existing = store.get(connection, "comments", doc_id)["data"]
            except store.NotFound:
                existing = {}
            hidden = sealed(who)
            if existing.get("card_id") in hidden or (isinstance(changes, dict) and changes.get("card_id") in hidden):
                raise store.NotFound("That item does not exist.")   # comments on a restricted card are an admin matter
            if existing.get("author", who["person_id"]) != who["person_id"]:
                raise ApiError(403, "forbidden", "Only the person who wrote a comment, or an admin, can change or delete it.")
        if collection == store.CARDS and not admin_role and doc_id is not None:
            try:
                existing = store.get(connection, store.CARDS, doc_id)["data"]
            except store.NotFound:
                existing = None
            hidden = sealed(who)
            under_hidden = isinstance(changes, dict) and (changes.get("parent") in hidden or changes.get("venture") in hidden)
            if restricted(existing) or restricted(changes) or doc_id in hidden or under_hidden:
                # restricted cards are an admin matter, and so is the id of one that was removed:
                # nobody else may bring that id back and inherit its comments and history
                raise store.NotFound("That item does not exist.")
        if not admin_role and collection != store.CARDS and doc_id is not None:
            hidden = sealed(who)
            try:
                existing = store.get(connection, collection, doc_id)["data"]
            except store.NotFound:
                existing = None
            if doc_id in hidden or store.linked_to(existing, hidden) or store.linked_to(changes, hidden):
                raise store.NotFound("That item does not exist.")   # nothing may be read from, or hung on, a card you cannot see

    def whole_tree_or_refuse(card_id, who):
        """Archiving reaches every card under this one. Nobody archives, or is shown, a card they may not see."""
        may_write(store.CARDS, who, card_id, deleting=True)
        if who["role"] != "admin" and set(store.descendants(connection, card_id)) & sealed(who):
            raise ApiError(403, "forbidden", "Part of what sits under this card can only be archived by an admin.")

    def need_version(collection, doc_id, expected, claimed=None):
        """An edit or delete of a card must name the version it started from, so nothing is overwritten blind."""
        if collection not in VERSIONED or expected is not None or isinstance(claimed, int):
            return
        try:
            store.get(connection, collection, doc_id)
        except store.NotFound:
            return  # a new card has no earlier version
        raise ApiError(428, "version_required", "Say which version of the card your change is based on.")

    @app.get("/healthz")
    def healthz():
        connection.execute("SELECT 1").fetchone()
        return {"ok": True, "release": RELEASE}

    # ---- the data API the canvas uses ----
    @app.get("/api/sync")
    def sync(since: int = 0, who=Depends(person)):
        hidden = sealed(who)
        if since <= 0:
            docs = [doc for name in sorted(store.COLLECTIONS - HIDDEN) for doc in store.list_docs(connection, name) if may_see(doc, who, hidden)]
            return {"seq": store.latest_seq(connection), "full": True, "changes": docs}
        result = store.changes_since(connection, since)
        changes = []
        for doc in result["changes"]:
            if doc["collection"] in HIDDEN:
                continue
            if not may_see(doc, who, hidden):
                # Something this person may not see changed. If they could see it before (it has only
                # just become restricted), tell their screen to drop it. Otherwise say nothing at all,
                # not even that it exists.
                if not store.was_visible_since(connection, doc["collection"], doc["id"], since, hidden):
                    continue
                doc = doc | {"deleted": True, "data": None}
            changes.append(doc)
        return {"seq": result["seq"], "full": False, "changes": changes}

    @app.get("/api/docs/{collection}")
    def list_collection(collection: str, include_archived: bool = False, who=Depends(person)):
        visible(collection)
        hidden = sealed(who)
        return {"docs": [doc for doc in store.list_docs(connection, collection, include_archived=include_archived) if may_see(doc, who, hidden)]}

    @app.get("/api/docs/{collection}/{doc_id}")
    def read_doc(collection: str, doc_id: str, who=Depends(person)):
        visible(collection)
        doc = store.get(connection, collection, doc_id)
        if not may_see(doc, who):
            raise store.NotFound("That item does not exist.")
        return doc

    @app.put("/api/docs/{collection}/{doc_id}")
    async def put_doc(collection: str, doc_id: str, request: Request, who=Depends(person)):
        data = await body(request)
        content = data.get("data")
        may_write(collection, who, doc_id, changes=content if isinstance(content, dict) else None)
        need_version(collection, doc_id, data.get("expected_version"), (content or {}).get("version") if isinstance(content, dict) else None)
        if collection == "settings" and doc_id == lanes.SETTINGS_ID:
            content = lanes.validate(content or {})
        if collection == "comments" and isinstance(content, dict):
            # The canvas lets a browser pick who it is commenting as. Here the author is always the real one.
            try:
                author = store.get(connection, "comments", doc_id)["data"].get("author")
            except store.NotFound:
                author = auth.actor_for(who).id
            content = content | {"author": author}
        return store.put(connection, collection, doc_id, content, auth.actor_for(who), expected_version=data.get("expected_version"))

    @app.patch("/api/docs/{collection}/{doc_id}")
    async def patch_doc(collection: str, doc_id: str, request: Request, who=Depends(person)):
        data = await body(request)
        changes = data.get("changes")
        may_write(collection, who, doc_id, changes=changes if isinstance(changes, dict) else None)
        if collection == "settings":
            raise ApiError(400, "invalid", "Save settings whole, not in parts.")
        need_version(collection, doc_id, data.get("expected_version"), (changes or {}).get("version") if isinstance(changes, dict) else None)
        if collection == "comments" and isinstance(changes, dict):
            changes.pop("author", None)
        return store.patch(connection, collection, doc_id, changes, auth.actor_for(who), expected_version=data.get("expected_version"))

    @app.delete("/api/docs/{collection}/{doc_id}")
    def delete_doc(collection: str, doc_id: str, expected_version: int | None = None, who=Depends(person)):
        may_write(collection, who, doc_id, deleting=True)
        need_version(collection, doc_id, expected_version)
        return store.delete(connection, collection, doc_id, auth.actor_for(who), expected_version=expected_version)

    @app.post("/api/cards/{card_id}/archive")
    def archive(card_id: str, who=Depends(person)):
        whole_tree_or_refuse(card_id, who)
        return {"changed": [doc for doc in store.set_archived(connection, card_id, True, auth.actor_for(who)) if may_see(doc, who)]}

    @app.post("/api/cards/{card_id}/unarchive")
    def unarchive(card_id: str, who=Depends(person)):
        whole_tree_or_refuse(card_id, who)
        return {"changed": [doc for doc in store.set_archived(connection, card_id, False, auth.actor_for(who)) if may_see(doc, who)]}

    @app.get("/api/search")
    def search(q: str = "", who=Depends(person)):
        hidden = sealed(who)
        return {"hits": store.search_cards(connection, q, allowed=lambda doc: may_see(doc, who, hidden))}

    def entry_visible(entry, who, hidden=None):
        """History follows the same rule as the items: nothing about a restricted card, at any point in
        its past, and nothing about its comments or runs, reaches anyone but an admin."""
        if entry["collection"] in HIDDEN:
            return False
        if who["role"] == "admin":
            return True
        hidden = sealed(who) if hidden is None else hidden
        versions = [entry["before"] or {}, entry["after"] or {}]
        if entry["collection"] == store.CARDS:
            return entry["id"] not in hidden and not any(restricted(data) for data in versions)
        return entry["id"] not in hidden and not any(store.linked_to(data, hidden) for data in versions)

    @app.get("/api/history")
    def history(collection: str | None = None, id: str | None = None, limit: int = 50, before: int | None = None, who=Depends(person)):
        if collection:
            visible(collection)
        entries = store.history(connection, collection=collection, doc_id=id, limit=limit, before_seq=before)
        hidden = sealed(who)
        return {"entries": [entry for entry in entries if entry_visible(entry, who, hidden)]}

    @app.post("/api/undo")
    async def undo(request: Request, who=Depends(person)):
        data = await body(request)
        if not isinstance(data.get("seq"), int):
            raise ApiError(400, "invalid", "Name the change to undo by its number.")
        found = [entry for entry in store.history(connection, limit=1, before_seq=data["seq"] + 1) if entry["seq"] == data["seq"]]
        if not found or not entry_visible(found[0], who):
            raise store.NotFound("That change does not exist.")
        # Undo is a change like any other: whoever could not make it by hand cannot make it by undoing.
        if found[0]["collection"] == "comments" and who["role"] != "admin":
            # The comment may be deleted right now, so its author comes from the change being undone.
            author = (found[0]["before"] or found[0]["after"] or {}).get("author")
            if author != who["person_id"]:
                raise ApiError(403, "forbidden", "Only the person who wrote a comment, or an admin, can bring it back or undo a change to it.")
        may_write(found[0]["collection"], who, found[0]["id"], deleting=found[0]["before"] is None,
                  changes=found[0]["before"] if isinstance(found[0]["before"], dict) else None)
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
    def agent_may_see(doc, hidden):
        """An agent sees what an editor sees: nothing restricted, and nothing under or linked to it."""
        return doc["id"] not in hidden and not restricted(doc["data"])

    def agent_cards_visible():
        hidden = store.sealed_cards(connection)
        return [doc["data"] for doc in store.list_docs(connection, store.CARDS) if agent_may_see(doc, hidden)]

    def agent_card_or_404(card_id):
        doc = store.get(connection, store.CARDS, card_id if isinstance(card_id, str) else "")
        if not agent_may_see(doc, store.sealed_cards(connection)):
            raise store.NotFound("That item does not exist.")
        return doc["data"]

    @app.get("/api/agent/cards")
    def agent_cards(who=Depends(agent)):
        return {"cards": agent_cards_visible()}

    @app.get("/api/agent/cards/{card_id}")
    def agent_card(card_id: str, who=Depends(agent)):
        card = agent_card_or_404(card_id)
        notes = [doc["data"] for doc in store.list_docs(connection, "comments") if doc["data"].get("card_id") == card_id]
        return {"card": card, "notes": sorted(notes, key=lambda note: note.get("created_at") or "")}

    @app.get("/api/agent/search")
    def agent_search(q: str = "", who=Depends(agent)):
        hidden = store.sealed_cards(connection)
        return {"cards": [doc["data"] for doc in store.search_cards(connection, q, allowed=lambda doc: agent_may_see(doc, hidden))]}

    @app.post("/api/agent/notes")
    async def agent_note(request: Request, who=Depends(agent)):
        data = await body(request)
        text, card_id = data.get("text"), data.get("card_id")
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise ApiError(400, "invalid", "A note needs 1 to 8,000 characters of text.")
        agent_card_or_404(card_id)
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
        if not isinstance(data.get("expected_version"), int):   # two admins must not overwrite each other blind
            raise ApiError(428, "version_required", "Say which version of the lane settings your change is based on.")
        return {"settings": lanes.save_settings(connection, data.get("settings") or {}, auth.actor_for(who), expected_version=data.get("expected_version"))}

    @app.post("/api/steps/{step_id}/run")
    async def run_step(step_id: str, request: Request, who=Depends(who_is.limited("ai", 20))):
        card_id = (await body(request)).get("card_id")
        if not isinstance(card_id, str):
            raise ApiError(400, "invalid", "Name the card.")
        if not may_see(store.get(connection, store.CARDS, card_id), who):
            raise store.NotFound("That item does not exist.")
        return {"run": await lanes.run_step(connection, step_id, card_id, auth.actor_for(who), transport=app.state.lane_transport)}

    @app.post("/api/runs/{run_id}/complete")
    async def complete_run(run_id: str, request: Request, who=Depends(person)):
        run = store.get(connection, "runs", run_id)
        if not may_see(run, who):   # a waiting step on a restricted card is an admin matter
            raise store.NotFound("That item does not exist.")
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
