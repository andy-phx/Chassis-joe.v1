"""Dev and prod copies, promote, and the back button.

Layout under one root folder:

    <root>/dev/code/            the dev copy's code (edited here, never in prod)
    <root>/dev/data/chassis.db  the dev copy's own data
    <root>/prod/releases/<id>/  every version of the code that prod has run
    <root>/prod/current         a link to the release prod runs now
    <root>/prod/data/chassis.db prod's data, never touched by promote or back
    <root>/prod/backups/        a data backup taken before every promote

Promote copies dev's code into a new release, proves it starts against a copy of prod's
data, and only then switches the link. Back switches the link to the release before.
Data is separate from code, so going back never loses cards.
"""
import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", "node_modules", "data", ".git", "*.db", "*.db-wal", "*.db-shm")


class ReleaseError(Exception):
    pass


def _prod(root):
    return Path(root) / "prod"


def releases(root):
    folder = _prod(root) / "releases"
    return sorted(p.name for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []


def current(root):
    link = _prod(root) / "current"
    return os.path.basename(os.readlink(link)) if link.is_symlink() else None


def _log(root, event):
    log = _prod(root) / "releases.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event | {"at": datetime.now(timezone.utc).isoformat(timespec="seconds")}) + "\n")


def _switch(root, release_id):
    """Swap the link in one step, so prod never points at nothing."""
    prod = _prod(root)
    staged = prod / ".current.next"
    staged.unlink(missing_ok=True)
    os.symlink(Path("releases") / release_id, staged)
    os.replace(staged, prod / "current")


def _restart(restart_command):
    """Run the restart command as a fixed program with arguments. No shell reads it."""
    if restart_command:
        done = subprocess.run(shlex.split(restart_command), capture_output=True, text=True)
        if done.returncode:
            raise ReleaseError(f"The restart command failed: {done.stderr.strip() or done.stdout.strip()}")


def smoke_check(code_dir, data_file):
    """Start the code against a copy of the data and prove the app answers and the cards load."""
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / "check.db"
        if Path(data_file).exists():
            with sqlite3.connect(data_file) as source, sqlite3.connect(copy) as target:
                source.backup(target)
        script = (
            "import sys, json\n"
            "from fastapi.testclient import TestClient\n"
            "from chassis_app.api import create_app\n"
            "from chassis_app import store, auth\n"
            "app = create_app(sys.argv[1])\n"
            "client = TestClient(app)\n"
            "health = client.get('/healthz'); assert health.status_code == 200, health.text\n"
            "connection = app.state.connection\n"
            "cards = len(store.list_docs(connection, 'records'))\n"
            "auth.create_person(connection, name='Release Check', email='release-check@chassis.invalid', role='editor', password='release-check-only-0001')\n"
            "ok = client.post('/api/login', json={'email': 'release-check@chassis.invalid', 'password': 'release-check-only-0001'})\n"
            "assert ok.status_code == 200, ok.text\n"
            "synced = client.get('/api/sync'); assert synced.status_code == 200, synced.text\n"
            "assert client.get('/login').status_code == 200\n"
            "import chassis_app.builder, chassis_app.lanes  # the builder must still start after this change\n"
            "print(json.dumps({'cards': cards}))\n")
        # The version being checked gets none of this process's settings or keys.
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": scratch, "LANG": "C.UTF-8",
               "PYTHONPATH": str(code_dir), "CHASSIS_INSECURE_COOKIE": "1", "CHASSIS_SCRYPT_N": "4096"}
        done = subprocess.run([sys.executable, "-c", script, str(copy)], cwd=code_dir, env=env, capture_output=True, text=True, timeout=120)
        if done.returncode:
            raise ReleaseError("The new version failed its checks and was not promoted:\n" + (done.stderr.strip() or done.stdout.strip())[-1500:])
        return json.loads(done.stdout.strip().splitlines()[-1])


def promote(root, *, restart_command=None, note=""):
    """Move dev's code to prod, but only if it passes its checks against prod's data."""
    root = Path(root)
    dev_code, prod = root / "dev" / "code", _prod(root)
    if not (dev_code / "chassis_app").is_dir():
        raise ReleaseError(f"No dev code found at {dev_code}")
    (prod / "releases").mkdir(parents=True, exist_ok=True)
    (prod / "data").mkdir(parents=True, exist_ok=True)
    release_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    known = releases(root)
    while known and release_id <= known[-1]:  # release names must sort in the order they were made
        time.sleep(0.001)
        release_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    target = prod / "releases" / release_id
    shutil.copytree(dev_code, target, ignore=IGNORE, symlinks=True)
    data_file = prod / "data" / "chassis.db"
    try:
        result = smoke_check(target, data_file)
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        _log(root, {"event": "promote_refused", "release": release_id})
        raise
    backup_file = None
    if data_file.exists():
        (prod / "backups").mkdir(exist_ok=True)
        backup_file = prod / "backups" / f"before-{release_id}.db"
        with sqlite3.connect(data_file) as source, sqlite3.connect(backup_file) as copy:
            source.backup(copy)
    previous = current(root)
    _switch(root, release_id)
    try:
        _restart(restart_command)
    except ReleaseError:
        if previous:
            _switch(root, previous)
            _restart(restart_command)
        raise
    _log(root, {"event": "promote", "release": release_id, "previous": previous, "cards": result["cards"], "note": note})
    return {"release": release_id, "previous": previous, "cards": result["cards"], "backup": str(backup_file) if backup_file else None}


def back(root, *, restart_command=None):
    """The back button: prod returns to the version it ran before the last promote."""
    root = Path(root)
    now_running, known = current(root), releases(root)
    if now_running is None or now_running not in known:
        raise ReleaseError("Prod has no release to go back from.")
    earlier = [name for name in known if name < now_running]
    if not earlier:
        raise ReleaseError("There is no earlier version to go back to.")
    target = earlier[-1]
    _switch(root, target)
    _restart(restart_command)
    _log(root, {"event": "back", "release": target, "from": now_running})
    return {"release": target, "from": now_running}


def refresh_dev(root):
    """Give dev a fresh copy of prod's cards to work against. Prod's data is only read.

    Dev runs code that has not been reviewed, so the copy carries no logins: accounts,
    sessions, sign-in tickets and the history of People entries are left out. Create dev's
    own logins afterwards with `chassisctl add-person` under dev's settings.
    """
    root = Path(root)
    source, target = _prod(root) / "data" / "chassis.db", root / "dev" / "data" / "chassis.db"
    if not source.exists():
        raise ReleaseError("Prod has no data yet.")
    target.parent.mkdir(parents=True, exist_ok=True)
    for leftover in (target, Path(str(target) + "-wal"), Path(str(target) + "-shm")):
        leftover.unlink(missing_ok=True)
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as original, sqlite3.connect(target) as copy:
        original.backup(copy)
    scrub = sqlite3.connect(target)
    try:
        for table in ("sessions", "login_tickets", "accounts", "ai_usage", "lane_usage"):
            scrub.execute(f"DELETE FROM {table}")
        scrub.execute("DELETE FROM docs WHERE collection IN ('users', 'settings', 'builder_messages')")
        scrub.execute("DELETE FROM history WHERE collection IN ('users', 'settings', 'builder_messages')")
        scrub.commit()
        scrub.execute("VACUUM")
    finally:
        scrub.close()
    try:  # dev runs as its own user; the folder's group lets it open the copy
        os.chmod(target, 0o660)
    except OSError:
        pass
    return str(target)


def status(root):
    return {"current": current(root), "releases": releases(root)}
