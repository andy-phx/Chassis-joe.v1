"""The builder: a chat for changing Chassis by prompting.

It is its own small server, separate from the Chassis app it edits. It is started from the
prod release (stable code) and works on the dev copy's code, so a change that breaks dev
cannot break the builder, and the back buttons keep working.

What happens to a prompt:
1. The coding agent (set by CHASSIS_BUILDER_COMMAND) runs inside the dev code folder.
2. Its change waits for review. Dev is restarted so the admin can look at it there.
3. The admin presses Keep (the change is saved as a version, a Git commit in the dev
   folder) or Discard (dev goes back to how it was).
Nothing reaches prod until an admin presses Promote, which runs the promote checks.

Only admins with two-step login can use it. Every prompt, the exact command that ran, and
every Keep, Discard, Promote and Back is written to an append-only log.

Settings, all from the environment:
  CHASSIS_ROOT              the folder that holds dev/ and prod/           (required)
  CHASSIS_BUILDER_COMMAND   the agent command; the prompt is added as the last argument
  CHASSIS_DEV_RESTART       command that restarts the dev copy
  CHASSIS_PROD_RESTART      command that restarts prod
  CHASSIS_BUILDER_TIMEOUT   seconds one prompt may run (default 900)
  CHASSIS_BUILDER_AUDIT     where the audit log goes (default <root>/builder-audit.log)

The restart commands are run as fixed programs with arguments. No shell reads them.
"""
import json
import os
import secrets
import shlex
import subprocess
import sys
import threading
from datetime import datetime, timezone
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


def _restart(command):
    """Start a restart command in the background, as a fixed program with arguments."""
    if command:
        subprocess.Popen(shlex.split(command), start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def pending(code):
    """Files the agent changed that are waiting for Keep or Discard."""
    if not (Path(code) / ".git").exists():
        return []
    lines = _git(code, "status", "--porcelain", "--untracked-files=all").stdout.splitlines()
    return sorted(line[3:].strip().strip('"') for line in lines if line.strip())


def change_summary(code):
    """A short, readable summary of the waiting change: lines added and removed per file."""
    _git(code, "add", "-N", ".")
    return _git(code, "diff", "--stat", "HEAD").stdout.strip()[-3000:]


def discard(code):
    _git(code, "reset", "-q", "--hard", "HEAD")
    _git(code, "clean", "-fdq")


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
    audit_file = Path(os.environ.get("CHASSIS_BUILDER_AUDIT") or root / "builder-audit.log")
    connection = db.connect(db_file)
    db.init(connection)
    app = FastAPI(title="Chassis builder", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.connection = connection
    who_is = webauth.install(app, connection, web_dir, extra_session=lambda: {"builder": True})
    job = {"running": False, "lock": threading.Lock(), "thread": None, "prompt": ""}

    def admin(who=Depends(who_is.admin)):
        """The builder can run code on the server, so a password alone is never enough."""
        if not who["two_step"]:
            raise ApiError(403, "two_step_required", "Set up two-step login (in Chassis, under Manage, Security) to use the builder.")
        return who

    def audit(event, who, **details):
        """One line per event, only ever added to."""
        audit_file.parent.mkdir(parents=True, exist_ok=True)
        line = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event,
                "who": who if isinstance(who, str) else f"{who['name']} <{who['email']}>"} | details
        with audit_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")

    def say(role, text, actor, **extra):
        message_id = "bm-" + secrets.token_hex(8)
        return store.put(connection, "builder_messages", message_id, {"role": role, "text": text} | extra, actor)["data"]

    def work(prompt, who):
        name = f"{who['name']} <{who['email']}>"
        try:
            command = os.environ.get("CHASSIS_BUILDER_COMMAND", "")
            if not command:
                say("builder", "No coding agent is set up on this server (CHASSIS_BUILDER_COMMAND).", store.SYSTEM, status="failed")
                audit("prompt_refused", name, reason="no agent command", prompt=prompt)
                return
            ensure_versions(code)
            arguments = shlex.split(command) + [prompt]
            audit("prompt", name, prompt=prompt, command=arguments[:-1], dev_version=head(code))
            try:
                done = subprocess.run(arguments, cwd=code, capture_output=True, text=True,
                                      timeout=int(os.environ.get("CHASSIS_BUILDER_TIMEOUT", "900")))
                output, failed = (done.stdout + ("\n" + done.stderr if done.returncode and done.stderr else "")).strip(), done.returncode != 0
            except subprocess.TimeoutExpired:
                output, failed = "The agent ran out of time.", True
            except OSError as exc:
                output, failed = f"The agent could not be started: {exc}", True
            if failed:
                discard(code)
                say("builder", output[-MAX_OUTPUT:] or "The agent failed.", store.SYSTEM, status="failed", note="Nothing was changed in dev.")
                audit("agent_failed", name, output=output[-2000:])
                return
            files = pending(code)
            if not files:
                say("builder", output[-MAX_OUTPUT:] or "Done. No files changed.", store.SYSTEM, status="done", files=[])
                audit("no_change", name)
                return
            summary = change_summary(code)
            note = rebuild_page(code) if any(name_.startswith("web/") for name_ in files) else ""
            job["prompt"] = prompt
            say("builder", output[-MAX_OUTPUT:] or "Done.", store.SYSTEM, status="review", files=files, summary=summary, note=note)
            audit("change_waiting", name, files=files, summary=summary)
            _restart(os.environ.get("CHASSIS_DEV_RESTART"))
        except Exception as exc:  # never leave the thread without an answer
            say("builder", f"Something went wrong: {exc}", store.SYSTEM, status="failed")
            audit("error", name, error=str(exc))
        finally:
            job["running"] = False

    def idle():
        if job["running"]:
            raise ApiError(409, "busy", "Wait for the builder to finish first.")

    def nothing_waiting():
        if pending(code):
            raise ApiError(409, "review", "A change is waiting. Keep it or discard it first.")

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "builder": True}

    @app.get("/api/builder/thread")
    def thread(who=Depends(admin)):
        messages = sorted((doc["data"] for doc in store.list_docs(connection, "builder_messages")), key=lambda m: m.get("created_at") or "")
        return {"messages": messages[-200:], "running": job["running"], "agent_ready": bool(os.environ.get("CHASSIS_BUILDER_COMMAND")),
                "waiting": [] if job["running"] else pending(code),
                "dev_version": head(code) if (code / ".git").exists() else None, "prod": release.status(root)}

    @app.post("/api/builder/prompt")
    async def prompt(request: Request, who=Depends(admin)):
        who_is.limiter.check("builder", who["id"], 6)
        text = (await body(request)).get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise ApiError(400, "invalid", "Write what to change, in up to 8,000 characters.")
        nothing_waiting()
        with job["lock"]:
            if job["running"]:
                raise ApiError(409, "busy", "The builder is still working on the last change.")
            job["running"] = True
        say("user", text.strip(), auth.actor_for(who))
        job["thread"] = threading.Thread(target=work, args=(text.strip(), who), daemon=True)
        job["thread"].start()
        return {"ok": True}

    @app.post("/api/builder/keep")
    def keep(who=Depends(admin)):
        idle()
        if not pending(code):
            raise ApiError(409, "conflict", "There is no change waiting.")
        saved = save_version(code, job["prompt"] or "change kept from the builder")
        say("builder", f"Kept. Dev is at version {saved['version']}.", auth.actor_for(who), status="done", change_version=saved["version"], files=saved["files"])
        audit("keep", who, version=saved["version"], files=saved["files"])
        return saved

    @app.post("/api/builder/discard")
    def discard_change(who=Depends(admin)):
        idle()
        files = pending(code)
        if not files:
            raise ApiError(409, "conflict", "There is no change waiting.")
        discard(code)
        say("builder", "Discarded. Dev is back to how it was.", auth.actor_for(who), status="done", files=files)
        audit("discard", who, files=files)
        _restart(os.environ.get("CHASSIS_DEV_RESTART"))
        return {"discarded": files, "version": head(code)}

    @app.post("/api/builder/undo-dev")
    def undo_dev(who=Depends(admin)):
        idle()
        nothing_waiting()
        result = undo_last(code)
        say("builder", f"Took back: {result['took_back']}", auth.actor_for(who), status="done", change_version=result["version"])
        audit("take_back", who, version=result["version"], took_back=result["took_back"])
        _restart(os.environ.get("CHASSIS_DEV_RESTART"))
        return result

    @app.post("/api/builder/promote")
    def promote(who=Depends(admin)):
        idle()
        nothing_waiting()
        try:
            result = release.promote(root, restart_command=os.environ.get("CHASSIS_PROD_RESTART"), note=f"promoted by {who['name']}")
        except release.ReleaseError as exc:
            say("builder", f"Promote refused. Prod was not changed.\n{exc}", auth.actor_for(who), status="failed")
            audit("promote_refused", who, reason=str(exc)[-500:])
            raise ApiError(409, "refused", "The new version failed its checks. Prod was not changed.")
        say("builder", f"Promoted to prod as {result['release']}.", auth.actor_for(who), status="done")
        audit("promote", who, release=result["release"], previous=result["previous"])
        return result

    @app.post("/api/builder/back")
    def back(who=Depends(admin)):
        try:
            result = release.back(root, restart_command=os.environ.get("CHASSIS_PROD_RESTART"))
        except release.ReleaseError as exc:
            raise ApiError(409, "refused", str(exc))
        say("builder", f"Prod went back to {result['release']}.", auth.actor_for(who), status="done")
        audit("back", who, release=result["release"], came_from=result["from"])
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
