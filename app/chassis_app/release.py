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


def _trail(root):
    """The versions prod has stepped through to reach the one it runs now, oldest first.
    Promote adds to the end. Back removes the end. So Back always returns to the version prod
    was running before, and never to one that was already backed away from."""
    file = _prod(root) / "trail.json"
    now_running = current(root)
    if file.exists():
        trail = [name for name in json.loads(file.read_text(encoding="utf-8")) if name in releases(root)]
        if trail and trail[-1] == now_running:
            return trail
    # No trail yet (an older layout): the best guess is every release up to the running one, in order.
    return [name for name in releases(root) if now_running and name <= now_running]


def _save_trail(root, trail):
    file = _prod(root) / "trail.json"
    scratch = file.with_suffix(".tmp")
    scratch.write_text(json.dumps(trail), encoding="utf-8")
    os.replace(scratch, file)


def _refuse_links(folder):
    """A release holds plain files and folders only. A link could point prod at a file outside the release."""
    for here, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = [name for name in dirs if name not in ("node_modules", "__pycache__", ".pytest_cache", ".git")]
        for name in dirs + files:
            path = os.path.join(here, name)
            if os.path.islink(path) or not (os.path.isdir(path) or os.path.isfile(path)):
                raise ReleaseError(f"Not promoted: {os.path.relpath(path, folder)} is a link or a special file. A release holds plain files only.")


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


def promote(root, *, restart_command=None, note="", source=None):
    """Move code to prod, but only if it passes its checks against prod's data.

    From the command line the code comes from the dev folder as it stands, which is the
    operator's own responsibility. The builder passes `source`: the kept, reviewed version
    taken out of its own store, never the live dev folder.
    """
    root = Path(root)
    dev_code, prod = Path(source) if source else root / "dev" / "code", _prod(root)
    if not (dev_code / "chassis_app").is_dir():
        raise ReleaseError(f"No dev code found at {dev_code}")
    if source is None:
        # Read dev the careful way: through folder handles, never following a link, so nothing
        # swapped in while the copy runs can point the release at a file outside dev.
        from chassis_app.snapshots import Versions, VersionError
        scratch = Path(tempfile.mkdtemp(prefix="promote-read-", dir=prod if prod.is_dir() else None))
        try:
            reader = Versions(scratch / "store", dev_code)
            try:
                manifest, problems = reader.scan()
            except VersionError as exc:
                raise ReleaseError(f"Not promoted: {exc}")
            if problems:
                raise ReleaseError("Not promoted. A release holds plain files only, and dev holds a link or something else that is not allowed: " + "; ".join(problems[:5]))
            reader.write_out(manifest, scratch / "code")
            return promote(root, restart_command=restart_command, note=note, source=scratch / "code")
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
    _refuse_links(dev_code)
    (prod / "releases").mkdir(parents=True, exist_ok=True)
    (prod / "data").mkdir(parents=True, exist_ok=True)
    release_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    known = releases(root)
    while known and release_id <= known[-1]:  # release names must sort in the order they were made
        time.sleep(0.001)
        release_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    target = prod / "releases" / release_id
    shutil.copytree(dev_code, target, ignore=IGNORE, symlinks=False)
    _refuse_links(target)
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
    previous, trail = current(root), _trail(root)
    _switch(root, release_id)
    try:
        _restart(restart_command)
    except ReleaseError:
        if previous:
            _switch(root, previous)
            _restart(restart_command)
        raise
    _save_trail(root, trail + [release_id])
    _log(root, {"event": "promote", "release": release_id, "previous": previous, "cards": result["cards"], "note": note})
    return {"release": release_id, "previous": previous, "cards": result["cards"], "backup": str(backup_file) if backup_file else None}


def back(root, *, restart_command=None):
    """The back button: prod returns to the version it ran before the last promote."""
    root = Path(root)
    now_running, known = current(root), releases(root)
    if now_running is None or now_running not in known:
        raise ReleaseError("Prod has no release to go back from.")
    trail = _trail(root)
    if len(trail) < 2:
        raise ReleaseError("There is no earlier version to go back to.")
    target = trail[-2]
    _switch(root, target)
    _save_trail(root, trail[:-1])
    try:
        _restart(restart_command)
    except ReleaseError:
        # Prod is still running the version it had. Put the link and the path back to match it.
        _switch(root, now_running)
        _save_trail(root, trail)
        _log(root, {"event": "back_failed", "release": target, "from": now_running})
        raise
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
    # The copy still holds prod's logins until it is cleaned, so it is made and cleaned in a
    # folder only this user can open, and only the cleaned file is moved to where dev can read it.
    private = Path(tempfile.mkdtemp(prefix="dev-copy-", dir=_prod(root)))
    os.chmod(private, 0o700)
    final, target = target, private / "chassis.db"
    with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as original, sqlite3.connect(target) as copy:
        original.backup(copy)
    os.chmod(target, 0o600)
    scrub = sqlite3.connect(target)
    try:
        for table in ("sessions", "login_tickets", "accounts", "ai_usage", "lane_usage"):
            scrub.execute(f"DELETE FROM {table}")
        scrub.execute("DELETE FROM docs WHERE collection IN ('users', 'settings', 'builder_messages', 'runs')")
        scrub.execute("DELETE FROM history WHERE collection IN ('users', 'settings', 'builder_messages', 'runs')")
        # Restricted cards keep their place on the board (so nothing under them is orphaned) but lose
        # their content, their comments and their history. Dev runs code nobody has reviewed.
        from chassis_app import store as _store
        scrub.row_factory = sqlite3.Row
        sealed = _store.sealed_cards(scrub)
        scrub.row_factory = None
        for card_id in sealed:
            row = scrub.execute("SELECT data FROM docs WHERE collection = 'records' AND id = ?", (card_id,)).fetchone()
            old = json.loads(row[0]) if row else {}
            blank = {key: old[key] for key in ("id", "type", "parent", "venture", "status", "version", "created_at", "updated_at", "archived") if key in old}
            blank |= {"title": "Restricted card (content not copied to dev)", "sensitivity": "restricted"}
            scrub.execute("UPDATE docs SET data = ? WHERE collection = 'records' AND id = ? AND deleted = 0", (json.dumps(blank), card_id))
            scrub.execute("DELETE FROM history WHERE collection = 'records' AND doc_id = ?", (card_id,))
        # Everything linked to a sealed card goes too: comments, sticky notes, Homer chats and summaries.
        for collection, doc_id, data in scrub.execute("SELECT collection, id, data FROM docs WHERE collection != 'records'").fetchall():
            if doc_id in sealed or _store.linked_to(json.loads(data), sealed):
                scrub.execute("DELETE FROM docs WHERE collection = ? AND id = ?", (collection, doc_id))
                scrub.execute("DELETE FROM history WHERE collection = ? AND doc_id = ?", (collection, doc_id))
        for seq, collection, before, after in scrub.execute("SELECT seq, collection, before, after FROM history WHERE collection != 'records'").fetchall():
            if any(text and _store.linked_to(json.loads(text), sealed) for text in (before, after)):
                scrub.execute("DELETE FROM history WHERE seq = ?", (seq,))
        scrub.commit()
        scrub.execute("VACUUM")
    finally:
        scrub.close()
    for leftover in (final, Path(str(final) + "-wal"), Path(str(final) + "-shm")):
        leftover.unlink(missing_ok=True)
    try:
        shutil.copyfile(target, final)
        os.chmod(final, 0o660)   # dev runs as its own user; the folder's group lets it open the copy
    finally:
        shutil.rmtree(private, ignore_errors=True)
    return str(final)


def status(root):
    return {"current": current(root), "releases": releases(root)}
