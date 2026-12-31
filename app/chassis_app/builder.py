"""The builder: a chat for changing Chassis by prompting.

It is its own small server, separate from the Chassis app it edits. It is started from the
prod release (stable code) and works on the dev copy's code, so a change that breaks dev
cannot break the builder, and the back buttons keep working.

What happens to a prompt:
1. The coding agent (set by CHASSIS_BUILDER_COMMAND) runs inside the dev code folder.
2. Its change waits for review. Dev is restarted so the admin can look at it there.
3. The admin presses Keep (the change is saved as a version in the builder's own store)
   or Discard (dev goes back to how it was).
Nothing reaches prod until an admin presses Promote, which runs the promote checks.

What is reviewed is what is kept, and what is kept is what is promoted. The builder copies
the dev folder's bytes into its own store and draws the review from those. It runs no
program on the dev folder and reads no settings from it (see snapshots.py). Promote takes
the kept version out of that store, never the live dev folder. If anything in dev changes
after the review was shown, Keep refuses.

The agent only ever sees a short, clean set of environment variables and runs in its own
process group so a timeout stops what it started.

Only admins with two-step login can use it. Every prompt, the exact command that ran, and
every Keep, Discard, Promote and Back is written to an append-only log.

Settings, all from the environment:
  CHASSIS_ROOT              the folder that holds dev/ and prod/           (required)
  CHASSIS_BUILDER_COMMAND   the agent command; the prompt is added as the last argument
  CHASSIS_DEV_RESTART       command that restarts the dev copy
  CHASSIS_PROD_RESTART      command that restarts prod
  CHASSIS_BUILDER_TIMEOUT   seconds one prompt may run (default 900)
  CHASSIS_BUILDER_DIR       the builder's own folder (default <root>/builder): version history,
                            chat and audit log. The agent and the dev copy must not be able to write it.
  CHASSIS_BUILDER_REBUILD   optional command that rebuilds the page in the agent's sandbox
  CHASSIS_BUILDER_SESSION_HOURS  how long a sign-in is good for here (default 8)

The restart commands are run as fixed programs with arguments. No shell reads them.
"""
import json
import os
import secrets
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from chassis_app import auth, db, release, store, webauth
from chassis_app.snapshots import ChangedSinceReview, VersionError, Versions
from chassis_app.webauth import COOKIE, ApiError, body

WEB_DIR = Path(__file__).resolve().parent.parent / "web" / "dist"
MAX_OUTPUT = 20000


def agent_environment():
    """What the coding agent is allowed to see. Prod's settings and keys are not passed on.

    Only PATH, a home folder, the language, and the variables named in
    CHASSIS_BUILDER_PASS_ENV (default: ANTHROPIC_API_KEY) reach the agent.
    """
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": os.environ.get("LANG", "C.UTF-8"),
           "HOME": os.environ.get("CHASSIS_BUILDER_HOME") or os.environ.get("HOME", "/tmp")}
    for name in os.environ.get("CHASSIS_BUILDER_PASS_ENV", "ANTHROPIC_API_KEY").split(","):
        name = name.strip()
        if name and name in os.environ:
            env[name] = os.environ[name]
    return env


def _tail(stream, keep, limit=64 * 1024):
    """Read everything a program writes, keeping only the last part. Its output can never fill this server's memory."""
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            keep.append(chunk)
            while sum(len(part) for part in keep) > limit and len(keep) > 1:
                keep.pop(0)
    except (OSError, ValueError):
        pass


def run_agent(arguments, code, timeout):
    """Run the agent in its own process group, and on a timeout stop it and everything it started."""
    try:
        process = subprocess.Popen(arguments, cwd=code, env=agent_environment(), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except OSError as exc:
        return f"The agent could not be started: {exc}", True
    out, err = [], []
    readers = [threading.Thread(target=_tail, args=(process.stdout, out), daemon=True),
               threading.Thread(target=_tail, args=(process.stderr, err), daemon=True)]
    for reader in readers:
        reader.start()
    timed_out = False
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
    try:  # the agent, and anything it left running in the background
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        # The agent runs as another user (as it should on a server), so this process may not stop it.
        # deploy/run-agent sets its own time limit, and CHASSIS_BUILDER_STOP stops what is left.
        process.kill()
    if timed_out:
        return "The agent ran out of time and was stopped.", True
    for reader in readers:
        reader.join(timeout=5)

    def text(parts):   # odd bytes in the output are shown as marks; they never stop the review
        return b"".join(parts)[-64 * 1024:].decode("utf-8", "replace")
    return (text(out) + ("\n" + text(err) if process.returncode and err else "")).strip(), process.returncode != 0


def run_fixed(setting, code, seconds=120):
    """Run one of the fixed helper commands (stop what the agent left running, unlock dev), if it is set."""
    command = os.environ.get(setting, "")
    if not command:
        return ""
    output, failed = run_agent(shlex.split(command), code, seconds)
    return output[-400:] if failed else ""


def _restart(command):
    """Start a restart command in the background, as a fixed program with arguments."""
    if command:
        subprocess.Popen(shlex.split(command), start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def rebuild_page(code):
    """Rebuild the canvas page after a change to the web folder.

    The build script lives in the dev folder, so the agent can edit it. The builder never
    runs it as itself. It runs only if CHASSIS_BUILDER_REBUILD names a command (which should
    start it as the agent's low-privilege user), with the same bare environment the agent gets.
    """
    command = os.environ.get("CHASSIS_BUILDER_REBUILD", "")
    if not command:
        return "The page was not rebuilt. Rebuild it in dev to see changes to the web folder."
    output, failed = run_agent(shlex.split(command), Path(code) / "web", 300)
    return "The page rebuild failed: " + output[-400:] if failed else ""


def create_builder_app(db_file=None, root=None, web_dir=None):
    root = Path(root or os.environ["CHASSIS_ROOT"])
    code = root / "dev" / "code"
    # Everything the builder keeps for itself sits in one folder that neither the agent nor
    # the dev copy should be able to write: the version history, the chat and the audit log.
    own = Path(os.environ.get("CHASSIS_BUILDER_DIR") or root / "builder")
    own.mkdir(parents=True, exist_ok=True)
    versions = Versions(own / "versions", code)
    web_dir = Path(web_dir or os.environ.get("CHASSIS_WEB_DIR") or WEB_DIR)
    audit_file = Path(os.environ.get("CHASSIS_BUILDER_AUDIT") or own / "audit.log")
    connection = db.connect(db_file, must_exist=True)   # prod's accounts: who may sign in. Never a new, empty store.
    db.init(connection)
    chat = db.connect(own / "builder.db")    # the builder's own file: its chat never enters prod's data
    db.init(chat)
    max_age = float(os.environ.get("CHASSIS_BUILDER_SESSION_HOURS", "8")) * 3600
    app = FastAPI(title="Chassis builder", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.connection = connection
    who_is = webauth.install(app, connection, web_dir, extra_session=lambda: {"builder": True})
    job = {"running": False, "lock": threading.Lock(), "thread": None, "prompt": ""}

    def admin(who=Depends(who_is.admin)):
        """The builder can run code on the server. It needs a session that itself passed the
        second step, recently. An account that merely has two-step switched on is not enough."""
        if not who["two_step"]:
            raise ApiError(403, "two_step_required", "Set up two-step login (in Chassis, under Manage, Security) to use the builder.")
        signed_in = datetime.fromisoformat(who["signed_in_at"].replace("Z", "+00:00"))
        if not who.get("strong_session") or (datetime.now(timezone.utc) - signed_in).total_seconds() > max_age:
            raise ApiError(401, "auth", "Sign in again with your code to use the builder.")
        return who

    def audit(event, who, **details):
        """One line per event, only ever added to."""
        audit_file.parent.mkdir(parents=True, exist_ok=True)
        line = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event,
                "who": who if isinstance(who, str) else f"{who['name']} <{who['email']}>"} | details
        with audit_file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")

    def brief(files):
        """A file list short enough to store and log, however many files changed."""
        files = list(files or [])
        return files[:200] + ([f"... and {len(files) - 200} more"] if len(files) > 200 else [])

    def baseline():
        """What prod runs now. The builder's first record starts from that, not from whatever is in dev."""
        link = root / "prod" / "current"
        return link.resolve() if link.is_symlink() else None

    def read_dev():
        """Stop anything the agent left running, then read dev into the builder's store."""
        run_fixed("CHASSIS_BUILDER_STOP", code)
        return versions.check()

    def say(role, text, actor, **extra):
        if "files" in extra:
            extra["files"] = brief(extra["files"])
        message_id = "bm-" + secrets.token_hex(8)
        return store.put(chat, "builder_messages", message_id, {"role": role, "text": text} | extra, actor)["data"]

    def work(prompt, who):
        name = f"{who['name']} <{who['email']}>"
        try:
            command = os.environ.get("CHASSIS_BUILDER_COMMAND", "")
            if not command:
                say("builder", "No coding agent is set up on this server (CHASSIS_BUILDER_COMMAND).", store.SYSTEM, status="failed")
                audit("prompt_refused", name, reason="no agent command", prompt=prompt)
                return
            versions.ensure(baseline())
            arguments = shlex.split(command) + [prompt]
            audit("prompt", name, prompt=prompt, command=arguments[:-1], dev_version=versions.head())
            output, failed = run_agent(arguments, code, int(os.environ.get("CHASSIS_BUILDER_TIMEOUT", "900")))
            if failed:
                run_fixed("CHASSIS_BUILDER_STOP", code)
                run_fixed("CHASSIS_BUILDER_UNLOCK", code)
                try:
                    versions.discard()
                    note = "Nothing was changed in dev."
                except VersionError as exc:
                    note = f"Part of what it did is still in dev and waits for you: {exc}"
                say("builder", output[-MAX_OUTPUT:] or "The agent failed.", store.SYSTEM, status="failed", note=note)
                audit("agent_failed", name, output=output[-2000:], left_in_dev=brief(versions.pending()))
                return
            read_dev()
            files = versions.pending()
            if not files:
                say("builder", output[-MAX_OUTPUT:] or "Done. No files changed.", store.SYSTEM, status="done", files=[])
                audit("no_change", name)
                return
            note = ""
            if any(name_.startswith("web/") and not name_.startswith("web/dist/") for name_ in files):
                note = rebuild_page(code)
                read_dev()                       # the rebuilt page is part of what gets reviewed
                files = versions.pending()
            summary = versions.summary()
            job["prompt"] = prompt
            audit("change_waiting", name, review=versions.review_id(), files=brief(files), summary=summary)
            say("builder", output[-MAX_OUTPUT:] or "Done.", store.SYSTEM, status="review", files=files, summary=summary, note=note)
            _restart(os.environ.get("CHASSIS_DEV_RESTART"))
        except Exception as exc:  # never leave the thread without an answer, and never leave dev unread
            try:
                read_dev()
            except Exception:
                pass
            waiting = brief(versions.pending()) if versions.exists() else []
            try:
                audit("error", name, error=str(exc)[:500], left_in_dev=waiting)
                say("builder", f"Something went wrong: {str(exc)[:500]}", store.SYSTEM, status="failed",
                    note="A change is waiting in dev. Look at it, then Keep or Discard." if waiting else "")
            except Exception:
                pass
        finally:
            job["running"] = False

    def idle():
        if job["running"]:
            raise ApiError(409, "busy", "Wait for the builder to finish first.")

    def nothing_waiting(look=False):
        """look=True reads dev again first, so a change made outside the builder is caught too."""
        if look and versions.exists():
            read_dev()
        if versions.pending():
            raise ApiError(409, "review", "A change is waiting. Keep it or discard it first.")

    @app.exception_handler(ChangedSinceReview)
    async def changed_since_review(_request, exc):
        audit("changed_since_review", "system", files=versions.pending())
        return JSONResponse({"error": {"code": "review", "message": str(exc)}}, status_code=409)

    @app.exception_handler(VersionError)
    async def version_error(_request, exc):
        audit("version_error", "system", error=str(exc))
        return JSONResponse({"error": {"code": "error", "message": f"The change could not be handled safely: {exc}"}}, status_code=500)

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "builder": True}

    @app.get("/api/builder/thread")
    def thread(who=Depends(admin)):
        messages = sorted((doc["data"] for doc in store.list_docs(chat, "builder_messages")), key=lambda m: m.get("created_at") or "")
        return {"messages": messages[-200:], "running": job["running"], "agent_ready": bool(os.environ.get("CHASSIS_BUILDER_COMMAND")),
                "waiting": [] if job["running"] else versions.pending(),
                "review_id": None if job["running"] else versions.review_id(),
                "blocked": [] if job["running"] else versions.problems(),
                "dev_version": versions.head(), "prod": release.status(root)}

    @app.get("/api/builder/change")
    def change(who=Depends(admin)):
        """The whole waiting change for review before Keep: every line, never cut. A change too
        large to show in full is marked as not allowed, and Keep refuses it."""
        if job["running"]:
            return {"id": None, "files": [], "diff": "", "confirm": [], "unshown": [], "problems": []}
        return versions.review()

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
    async def keep(request: Request, who=Depends(admin)):
        """Keep exactly the review this person was looking at. They send its id, and the name of every
        file that could not be shown line by line. Anything else is refused."""
        idle()
        data = await body(request)
        if not versions.pending():
            raise ApiError(409, "conflict", "There is no change waiting.")
        confirmed = data.get("confirmed") if isinstance(data.get("confirmed"), list) else []
        run_fixed("CHASSIS_BUILDER_STOP", code)
        try:
            saved = versions.save(job["prompt"] or "change kept from the builder", data.get("review_id"),
                                  [name for name in confirmed if isinstance(name, str)])
        except ChangedSinceReview:
            raise
        except VersionError as exc:
            audit("keep_blocked", who, reason=str(exc)[:500])
            raise ApiError(409, "blocked", str(exc))
        if saved is None:
            raise ApiError(409, "conflict", "There is no change waiting.")
        saved["files"] = brief(saved["files"])
        audit("keep", who, version=saved["version"], review=data.get("review_id"), files=saved["files"])   # logged first, so a kept version is never unrecorded
        try:
            say("builder", f"Kept. Dev is at version {saved['version']}.", auth.actor_for(who), status="done", change_version=saved["version"], files=saved["files"])
        except Exception as exc:
            audit("error", who, error=f"kept, but the chat line could not be written: {str(exc)[:200]}")
        return saved

    @app.post("/api/builder/discard")
    def discard_change(who=Depends(admin)):
        idle()
        run_fixed("CHASSIS_BUILDER_STOP", code)
        files = versions.pending()
        if not files:
            raise ApiError(409, "conflict", "There is no change waiting.")
        problem = run_fixed("CHASSIS_BUILDER_UNLOCK", code)   # undo any "read-only" the agent set on its own folders
        if problem:
            audit("unlock_failed", who, output=problem)
        versions.discard()
        say("builder", "Discarded. Dev is back to how it was.", auth.actor_for(who), status="done", files=files)
        audit("discard", who, files=brief(files))
        _restart(os.environ.get("CHASSIS_DEV_RESTART"))
        return {"discarded": files, "version": versions.head()}

    @app.post("/api/builder/undo-dev")
    def undo_dev(who=Depends(admin)):
        idle()
        nothing_waiting(look=True)
        try:
            result = versions.undo_last()
        except VersionError as exc:
            raise ApiError(409, "conflict", str(exc))
        say("builder", f"Took back: {result['took_back']}", auth.actor_for(who), status="done", change_version=result["version"])
        audit("take_back", who, version=result["version"], took_back=result["took_back"])
        _restart(os.environ.get("CHASSIS_DEV_RESTART"))
        return result

    @app.post("/api/builder/promote")
    def promote(who=Depends(admin)):
        idle()
        versions.ensure(baseline())
        nothing_waiting(look=True)      # anything in dev that was not reviewed and kept stops the promote
        staging = Path(tempfile.mkdtemp(prefix="promote-", dir=own))
        try:
            # Prod gets the kept version out of the builder's store, not whatever is in dev right now.
            versions.materialize(staging)
            result = release.promote(root, restart_command=os.environ.get("CHASSIS_PROD_RESTART"),
                                     note=f"promoted by {who['name']}; dev version {versions.head()}", source=staging)
        except release.ReleaseError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            say("builder", f"Promote refused. Prod was not changed.\n{exc}", auth.actor_for(who), status="failed")
            audit("promote_refused", who, reason=str(exc)[-500:])
            raise ApiError(409, "refused", "The new version failed its checks. Prod was not changed.")
        shutil.rmtree(staging, ignore_errors=True)
        say("builder", f"Promoted to prod as {result['release']}.", auth.actor_for(who), status="done")
        audit("promote", who, release=result["release"], previous=result["previous"], dev_version=versions.head())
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
