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

The agent only ever sees a short, clean set of environment variables, runs in its own
process group so a timeout stops everything it started, and cannot reach the version
history: that lives outside the folder it works in, and Git runs with hooks switched off.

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
import signal
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from chassis_app import auth, db, release, store, webauth
from chassis_app.webauth import COOKIE, ApiError, body

WEB_DIR = Path(__file__).resolve().parent.parent / "web" / "dist"
MAX_OUTPUT = 20000
# Files Git may leave out of versions. Anything else an ignore rule tries to hide is shown for review.
SAFE_IGNORED = ("node_modules/", "web/node_modules/", "web/dist/", "data/", ".pytest_cache/")
EXCLUDE = "node_modules/\nweb/dist/\ndata/\n__pycache__/\n.pytest_cache/\n*.pyc\n*.db\n*.db-wal\n*.db-shm\n"


class VersionError(RuntimeError):
    pass


class Versions:
    """The dev folder's version history.

    The history lives OUTSIDE the folder the agent can write to (<root>/builder/versions.git),
    and every Git command here runs with hooks and repository-supplied programs switched
    off. So nothing the agent writes into the dev folder can make Git run code when the
    builder saves, discards or lists a change.
    """

    def __init__(self, git_dir, code):
        self.git_dir, self.code = Path(git_dir), Path(code)

    def git(self, *args, check=False):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.git_dir.parent), "LANG": "C.UTF-8",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}
        done = subprocess.run(
            ["git", f"--git-dir={self.git_dir}", f"--work-tree={self.code}",
             "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false", "-c", "core.sshCommand=false",
             "-c", "protocol.allow=never", "-c", "diff.external=", "-c", "core.pager=cat", "-c", "commit.gpgsign=false",
             "-c", "user.name=Chassis builder", "-c", "user.email=builder@chassis.invalid", *args],
            capture_output=True, text=True, env=env, cwd=self.code)
        if check and done.returncode:
            raise VersionError(f"git {args[0]} failed: {(done.stderr or done.stdout).strip()[-300:]}")
        return done

    def exists(self):
        return (self.git_dir / "HEAD").exists()

    def ensure(self):
        """Create the history on first use and record the starting point."""
        if self.exists():
            return
        self.git_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", "--bare", str(self.git_dir)], capture_output=True, check=True,
                       env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
        self.git("config", "core.bare", "false", check=True)
        (self.git_dir / "info").mkdir(exist_ok=True)
        (self.git_dir / "info" / "exclude").write_text(EXCLUDE, encoding="utf-8")
        self.git("add", "-A", check=True)
        self.git("commit", "-q", "--allow-empty", "-m", "Starting point before the first builder change", check=True)

    def head(self):
        return self.git("rev-parse", "--short", "HEAD").stdout.strip() if self.exists() else None

    def _status(self):
        lines = self.git("status", "--porcelain", "--untracked-files=all", "--ignored=matching", check=True).stdout.splitlines()
        changed, hidden = [], []
        for line in lines:
            if not line.strip():
                continue
            name = line[3:].strip().strip('"')
            if " -> " in name:
                name = name.split(" -> ")[-1]
            if line.startswith("!!"):
                if name.startswith(SAFE_IGNORED) or "__pycache__/" in name or name.endswith((".pyc", ".db", ".db-wal", ".db-shm")):
                    continue
                hidden.append(name.rstrip("/"))
            else:
                changed.append(name)
        return sorted(changed), sorted(hidden)

    def pending(self):
        """Every file waiting for Keep or Discard, including any that an ignore rule tried to hide."""
        if not self.exists():
            return []
        changed, hidden = self._status()
        return sorted(set(changed + hidden))

    def summary(self):
        _, hidden = self._status()
        self.git("add", "-N", ".")
        if hidden:
            self.git("add", "-N", "-f", "--", *hidden)
        return self.git("diff", "--stat", "HEAD").stdout.strip()[-3000:]

    def diff(self):
        """Every waiting change as text: what was removed and what was added."""
        _, hidden = self._status()
        self.git("add", "-N", ".")
        if hidden:
            self.git("add", "-N", "-f", "--", *hidden)
        return self.git("diff", "--no-color", "--no-ext-diff", "HEAD", check=True).stdout

    def save(self, prompt):
        """Keep: commit everything that changed. Returns the version and its files, or None."""
        _, hidden = self._status()
        self.git("add", "-A", check=True)
        if hidden:
            self.git("add", "-f", "--", *hidden, check=True)
        if not self.git("status", "--porcelain", check=True).stdout.strip():
            return None
        self.git("commit", "-q", "-m", "builder: " + " ".join(prompt.split())[:70], check=True)
        files = self.git("show", "--name-only", "--format=", "HEAD", check=True).stdout.split()
        return {"version": self.head(), "files": files}

    def discard(self):
        """Put the dev folder back exactly as the last version had it."""
        self.git("reset", "-q", "--hard", "HEAD", check=True)
        self.git("clean", "-fdxq", "-e", "node_modules", "-e", "web/node_modules", "-e", "web/dist", "-e", "data", check=True)
        if self.pending():
            raise VersionError("Some of the change could not be removed from dev.")

    def undo_last(self):
        """Take back the most recent kept change, keeping the record that it happened."""
        subject = self.git("log", "-1", "--format=%s", check=True).stdout.strip()
        if not subject.startswith("builder:"):
            raise ApiError(409, "conflict", "There is no builder change left to take back.")
        if self.git("revert", "--no-edit", "HEAD").returncode:
            self.git("revert", "--abort")
            raise ApiError(500, "error", "That change could not be taken back cleanly.")
        return {"version": self.head(), "took_back": subject}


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


def run_agent(arguments, code, timeout):
    """Run the agent in its own process group, and on a timeout stop it and everything it started."""
    try:
        process = subprocess.Popen(arguments, cwd=code, env=agent_environment(), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    except OSError as exc:
        return f"The agent could not be started: {exc}", True
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            # The agent runs as another user (as it should on a server), so this process may not
            # stop it. deploy/run-agent sets its own time limit for exactly this case.
            process.kill()
            return "The agent ran out of time. It runs as another user, so its own time limit has to stop it.", True
        process.communicate()
        return "The agent ran out of time and was stopped.", True
    try:  # anything it left running in the background goes too
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    return (out + ("\n" + err if process.returncode and err else "")).strip(), process.returncode != 0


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
    home = Path(os.environ.get("CHASSIS_BUILDER_DIR") or root / "builder")
    home.mkdir(parents=True, exist_ok=True)
    versions = Versions(home / "versions.git", code)
    web_dir = Path(web_dir or os.environ.get("CHASSIS_WEB_DIR") or WEB_DIR)
    audit_file = Path(os.environ.get("CHASSIS_BUILDER_AUDIT") or home / "audit.log")
    connection = db.connect(db_file)          # prod's accounts: who may sign in
    db.init(connection)
    chat = db.connect(home / "builder.db")    # the builder's own file: its chat never enters prod's data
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

    def say(role, text, actor, **extra):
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
            versions.ensure()
            arguments = shlex.split(command) + [prompt]
            audit("prompt", name, prompt=prompt, command=arguments[:-1], dev_version=versions.head())
            output, failed = run_agent(arguments, code, int(os.environ.get("CHASSIS_BUILDER_TIMEOUT", "900")))
            if failed:
                versions.discard()
                say("builder", output[-MAX_OUTPUT:] or "The agent failed.", store.SYSTEM, status="failed", note="Nothing was changed in dev.")
                audit("agent_failed", name, output=output[-2000:])
                return
            files = versions.pending()
            if not files:
                say("builder", output[-MAX_OUTPUT:] or "Done. No files changed.", store.SYSTEM, status="done", files=[])
                audit("no_change", name)
                return
            summary = versions.summary()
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
        if versions.pending():
            raise ApiError(409, "review", "A change is waiting. Keep it or discard it first.")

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
                "dev_version": versions.head(), "prod": release.status(root)}

    @app.get("/api/builder/change")
    def change(who=Depends(admin)):
        """The whole waiting change, line by line, for review before Keep."""
        if job["running"] or not versions.pending():
            return {"files": [], "diff": ""}
        text = versions.diff()
        return {"files": versions.pending(), "diff": text[:400000], "cut": len(text) > 400000}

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
        if not versions.pending():
            raise ApiError(409, "conflict", "There is no change waiting.")
        saved = versions.save(job["prompt"] or "change kept from the builder")
        say("builder", f"Kept. Dev is at version {saved['version']}.", auth.actor_for(who), status="done", change_version=saved["version"], files=saved["files"])
        audit("keep", who, version=saved["version"], files=saved["files"])
        return saved

    @app.post("/api/builder/discard")
    def discard_change(who=Depends(admin)):
        idle()
        files = versions.pending()
        if not files:
            raise ApiError(409, "conflict", "There is no change waiting.")
        versions.discard()
        say("builder", "Discarded. Dev is back to how it was.", auth.actor_for(who), status="done", files=files)
        audit("discard", who, files=files)
        _restart(os.environ.get("CHASSIS_DEV_RESTART"))
        return {"discarded": files, "version": versions.head()}

    @app.post("/api/builder/undo-dev")
    def undo_dev(who=Depends(admin)):
        idle()
        nothing_waiting()
        result = versions.undo_last()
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
