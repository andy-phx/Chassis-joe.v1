"""The builder: a chat for changing Chassis by prompting.

It is its own small server, separate from the Chassis app it edits. It is started from the
prod release (stable code) and works on the dev copy's code, so a change that breaks dev
cannot break the builder, and the back buttons keep working.

What happens to a prompt:
1. The coding agent (set by CHASSIS_BUILDER_COMMAND) runs inside the dev code folder.
2. Whatever it changed is saved as a version (a Git commit in the dev folder).
3. The page is rebuilt if needed and dev is restarted.
Nothing reaches prod until an admin presses Promote, which runs the promote checks.

Settings, all from the environment:
  CHASSIS_ROOT              the folder that holds dev/ and prod/           (required)
  CHASSIS_BUILDER_COMMAND   the agent command; the prompt is added as the last argument
  CHASSIS_DEV_RESTART       command that restarts the dev copy
  CHASSIS_PROD_RESTART      command that restarts prod
  CHASSIS_BUILDER_TIMEOUT   seconds one prompt may run (default 900)
"""
import os
import secrets
import shlex
import subprocess
import sys
import threading
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from chassis_app import auth, db, release, store, webauth
from chassis_app.webauth import COOKIE, ApiError, body

WEB_DIR = Path(__file__).resolve().parent.parent / "web" / "dist"
MAX_OUTPUT = 20000
GIT_ID = ["-c", "user.name=Chassis builder", "-c", "user.email=builder@chassis.invalid"]


def _git(code, *args):
    return subprocess.run(["git", "-C", str(code), *GIT_ID, *args], capture_output=True, text=True)


def ensure_versions(code):
    """Make sure the dev folder keeps versions. The first run records the starting point."""
    if not (Path(code) / ".git").exists():
        _git(code, "init", "-q")
        (Path(code) / ".gitignore").write_text("node_modules/\nweb/dist/\ndata/\n__pycache__/\n*.db\n*.db-wal\n*.db-shm\n", encoding="utf-8") \
            if not (Path(code) / ".gitignore").exists() else None
        _git(code, "add", "-A")
        _git(code, "commit", "-q", "-m", "Starting point before the first builder change")


def head(code):
    return _git(code, "rev-parse", "--short", "HEAD").stdout.strip()


def save_version(code, prompt):
    """Commit what the agent changed. Returns the version id and the files, or None if nothing changed."""
    _git(code, "add", "-A")
    if not _git(code, "status", "--porcelain").stdout.strip():
        return None
    first_line = " ".join(prompt.split())[:70]
    done = _git(code, "commit", "-q", "-m", f"builder: {first_line}")
    if done.returncode:
        raise RuntimeError("The change could not be saved as a version: " + done.stderr.strip())
    files = _git(code, "show", "--name-only", "--format=", "HEAD").stdout.split()
    return {"version": head(code), "files": files}


def undo_last(code):
    """Take back the most recent builder change in dev, keeping the record that it happened."""
    subject = _git(code, "log", "-1", "--format=%s").stdout.strip()
    if not subject.startswith("builder:"):
        raise ApiError(409, "conflict", "There is no builder change left to take back.")
    done = _git(code, "revert", "--no-edit", "HEAD")
    if done.returncode:
        _git(code, "revert", "--abort")
        raise ApiError(500, "error", "That change could not be taken back cleanly.")
    return {"version": head(code), "took_back": subject}


def _run_shell(command):
    if command:
        subprocess.Popen(command, shell=True, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def rebuild_page(code):
    """Rebuild the canvas page when the web folder changed. Reports instead of failing the whole change."""
    script = Path(code) / "web" / "build.py"
    if not script.is_file() or not (Path(code) / "web" / "node_modules").is_dir():
        return "The page was not rebuilt (the web libraries are not installed in dev)."
    done = subprocess.run([sys.executable, str(script)], cwd=Path(code) / "web", capture_output=True, text=True, timeout=300)
    return "" if done.returncode == 0 else "The page rebuild failed: " + (done.stderr or done.stdout)[-400:]


def create_builder_app(db_file=None, root=None, web_dir=None):
    root = Path(root or os.environ["CHASSIS_ROOT"])
    code = root / "dev" / "code"
    web_dir = Path(web_dir or os.environ.get("CHASSIS_WEB_DIR") or WEB_DIR)
    connection = db.connect(db_file)
    db.init(connection)
    app = FastAPI(title="Chassis builder", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.connection = connection
    who_is = webauth.install(app, connection, web_dir, extra_session=lambda: {"builder": True})
    admin = who_is.admin
    job = {"running": False, "lock": threading.Lock(), "thread": None}

    def say(role, text, actor, **extra):
        message_id = "bm-" + secrets.token_hex(8)
        return store.put(connection, "builder_messages", message_id, {"role": role, "text": text} | extra, actor)["data"]

    def work(prompt, actor):
        try:
            command = os.environ.get("CHASSIS_BUILDER_COMMAND", "")
            if not command:
                say("builder", "No coding agent is set up on this server (CHASSIS_BUILDER_COMMAND).", store.SYSTEM, status="failed")
                return
            ensure_versions(code)
            before = head(code)
            try:
                done = subprocess.run(shlex.split(command) + [prompt], cwd=code, capture_output=True, text=True,
                                      timeout=int(os.environ.get("CHASSIS_BUILDER_TIMEOUT", "900")))
                output, failed = (done.stdout + ("\n" + done.stderr if done.returncode and done.stderr else "")).strip(), done.returncode != 0
            except subprocess.TimeoutExpired:
                output, failed = "The agent ran out of time.", True
            except OSError as exc:
                output, failed = f"The agent could not be started: {exc}", True
            if failed:
                _git(code, "reset", "-q", "--hard", before)
                _git(code, "clean", "-fdq")
                say("builder", output[-MAX_OUTPUT:] or "The agent failed.", store.SYSTEM, status="failed", note="Nothing was changed in dev.")
                return
            saved = save_version(code, prompt)
            if saved is None:
                say("builder", output[-MAX_OUTPUT:] or "Done. No files changed.", store.SYSTEM, status="done", files=[])
                return
            note = rebuild_page(code) if any(name.startswith("web/") for name in saved["files"]) else ""
            say("builder", output[-MAX_OUTPUT:] or "Done.", store.SYSTEM, status="done", change_version=saved["version"], files=saved["files"], note=note)
            _run_shell(os.environ.get("CHASSIS_DEV_RESTART"))
        except Exception as exc:  # never leave the thread without an answer
            say("builder", f"Something went wrong: {exc}", store.SYSTEM, status="failed")
        finally:
            job["running"] = False

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "builder": True}

    @app.get("/api/builder/thread")
    def thread(who=Depends(admin)):
        messages = sorted((doc["data"] for doc in store.list_docs(connection, "builder_messages")), key=lambda m: m.get("created_at") or "")
        return {"messages": messages[-200:], "running": job["running"], "agent_ready": bool(os.environ.get("CHASSIS_BUILDER_COMMAND")),
                "dev_version": head(code) if (code / ".git").exists() else None, "prod": release.status(root)}

    @app.post("/api/builder/prompt")
    async def prompt(request: Request, who=Depends(admin)):
        text = (await body(request)).get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise ApiError(400, "invalid", "Write what to change, in up to 8,000 characters.")
        with job["lock"]:
            if job["running"]:
                raise ApiError(409, "busy", "The builder is still working on the last change.")
            job["running"] = True
        actor = auth.actor_for(who)
        say("user", text.strip(), actor)
        job["thread"] = threading.Thread(target=work, args=(text.strip(), actor), daemon=True)
        job["thread"].start()
        return {"ok": True}

    @app.post("/api/builder/undo-dev")
    def undo_dev(who=Depends(admin)):
        if job["running"]:
            raise ApiError(409, "busy", "Wait for the builder to finish first.")
        result = undo_last(code)
        say("builder", f"Took back: {result['took_back']}", auth.actor_for(who), status="done", change_version=result["version"])
        _run_shell(os.environ.get("CHASSIS_DEV_RESTART"))
        return result

    @app.post("/api/builder/promote")
    def promote(who=Depends(admin)):
        if job["running"]:
            raise ApiError(409, "busy", "Wait for the builder to finish first.")
        try:
            result = release.promote(root, restart_command=os.environ.get("CHASSIS_PROD_RESTART"), note=f"promoted by {who['name']}")
        except release.ReleaseError as exc:
            say("builder", f"Promote refused. Prod was not changed.\n{exc}", auth.actor_for(who), status="failed")
            raise ApiError(409, "refused", "The new version failed its checks. Prod was not changed.")
        say("builder", f"Promoted to prod as {result['release']}.", auth.actor_for(who), status="done")
        return result

    @app.post("/api/builder/back")
    def back(who=Depends(admin)):
        try:
            result = release.back(root, restart_command=os.environ.get("CHASSIS_PROD_RESTART"))
        except release.ReleaseError as exc:
            raise ApiError(409, "refused", str(exc))
        say("builder", f"Prod went back to {result['release']}.", auth.actor_for(who), status="done")
        return result

    @app.get("/")
    def home(request: Request):
        if auth.from_session(connection, request.cookies.get(COOKIE)) is None:
            return RedirectResponse("/login", status_code=303)
        return FileResponse(web_dir / "builder.html")

    if (web_dir / "static").is_dir():
        app.mount("/static", StaticFiles(directory=web_dir / "static"), name="static")
    return app


def app_from_env():
    return create_builder_app()
