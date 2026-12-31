"""Import from the Claude-hosted canvas, plain-file export, backup and restore."""
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from chassis_app import db, store

IMPORTER = store.Actor("import", "Import", "system")


def read_export(path):
    """Accepts one JSON file shaped {collection: [{id, data}, ...]}."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("The export must be an object of collections.")
    cleaned = {}
    for name, docs in raw.items():
        if name not in store.COLLECTIONS:
            raise ValueError(f"Unknown collection in export: {name}")
        cleaned[name] = []
        for doc in docs:
            data = doc.get("data") if isinstance(doc, dict) and isinstance(doc.get("data"), dict) else doc
            doc_id = (doc.get("id") if isinstance(doc, dict) else None) or data.get("id")
            if not doc_id:
                raise ValueError(f"An item in {name} has no id.")
            if str(doc_id) in {seen_id for seen_id, _ in cleaned[name]}:
                raise ValueError(f"The export holds {name}/{doc_id} twice. Nothing was imported.")
            cleaned[name].append((str(doc_id), data))
    return cleaned


def import_export(connection, path, *, allow_existing=False, allow_missing_parents=False):
    """Load an export into an empty store and return the counts written per collection."""
    export = read_export(path)
    # People entries made when the first admin signed up do not count: the board itself must be empty.
    if not allow_existing and connection.execute("SELECT 1 FROM docs WHERE collection != 'users' AND deleted = 0 LIMIT 1").fetchone():
        raise ValueError("This store already has cards or board items. Import into an empty board, or pass --allow-existing.")
    existing_people = {row["id"] for row in connection.execute("SELECT id FROM docs WHERE collection = 'users'")}
    counts = {}
    with db.write(connection):   # all of it lands or none of it does, so a bad row never leaves half a board
        for name in sorted(export):
            for doc_id, data in export[name]:
                data = {key: value for key, value in data.items() if key != "version"}
                if name == store.CARDS:
                    data.setdefault("type", "task")
                if name == "users" and doc_id in existing_people:
                    continue   # never overwrite the entry of someone who already has a login
                try:
                    store.put(connection, name, doc_id, data, IMPORTER, check_parent=False)
                except store.StoreError as exc:
                    raise ValueError(f"{name}/{doc_id} could not be imported: {exc}. Nothing was imported.") from exc
            counts[name] = len(export[name])
        problems = verify_cards(connection)
        if problems and not allow_missing_parents:   # still inside the write: nothing is kept
            raise ValueError("Nothing was imported. These cards point at a parent that is not in the export: " + "; ".join(problems[:10]))
    return counts, problems


def verify_cards(connection):
    """After an import, name any card whose parent is missing."""
    cards = {doc["id"]: doc["data"] for doc in store.list_docs(connection, store.CARDS, include_archived=True)}
    return [f"{card_id}: parent {data['parent']} is missing" for card_id, data in cards.items()
            if data.get("parent") and data["parent"] not in cards]


def counts(connection):
    rows = connection.execute("SELECT collection, COUNT(*) AS n FROM docs WHERE deleted = 0 GROUP BY collection").fetchall()
    return {row["collection"]: row["n"] for row in rows}


def _safe_name(text):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-")[:120] or "card"


def export_files(connection, folder):
    """Write every card as a readable text file, so the cards can leave Chassis at any time."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    written = 0
    for doc in store.list_docs(connection, store.CARDS, include_archived=True):
        data = dict(doc["data"])
        body = "\n\n".join(part for part in (data.pop("notes", None), data.pop("body", None)) if part)
        lines = ["---"]
        for key in sorted(data):
            lines.append(f"{key}: {json.dumps(data[key], ensure_ascii=False)}")
        lines += ["---", "", f"# {data.get('title', doc['id'])}", "", body, ""]
        (folder / f"{_safe_name(doc['id'])}.md").write_text("\n".join(lines), encoding="utf-8")
        written += 1
    return written


def backup(connection, folder):
    """A complete, consistent copy of the store, safe to take while Chassis is running."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target = folder / f"chassis-{stamp}.db"
    with sqlite3.connect(target) as copy:
        connection.backup(copy)
    check = sqlite3.connect(target)
    try:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("The backup failed its integrity check.")
    finally:
        check.close()
    return target


def _check_backup(path):
    """A backup must exist, be undamaged, and be a Chassis store. Opening it must never create it."""
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"There is no backup file at {path}. Nothing was changed.")
    source = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("That backup file is damaged. Nothing was changed.")
        tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"docs", "history", "accounts"} <= tables:
            raise RuntimeError("That file is not a Chassis backup. Nothing was changed.")
    except sqlite3.DatabaseError as exc:
        raise RuntimeError("That file is not a Chassis backup. Nothing was changed.") from exc
    finally:
        source.close()


def _cards_in(path):
    """How much a store holds: every item on the board, plus every login."""
    look = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return (look.execute("SELECT COUNT(*) FROM docs WHERE deleted = 0").fetchone()[0]
                + look.execute("SELECT COUNT(*) FROM accounts").fetchone()[0])
    except sqlite3.DatabaseError:
        return 0
    finally:
        look.close()


def restore(backup_file, db_file, *, allow_empty=False):
    """Replace the store with a backup. Stop Chassis first.

    A backup with no cards never replaces a store that has cards, unless allow_empty is set:
    an empty "backup" is what a mistyped path produces.

    The backup is checked before anything is touched, the new store is built beside the old
    one, and the old one is kept as <name>.before-restore until the next restore.
    """
    backup_file, db_file = Path(backup_file), Path(db_file)
    _check_backup(backup_file)
    if not allow_empty and db_file.is_file() and _cards_in(backup_file) == 0 and _cards_in(db_file) > 0:
        raise RuntimeError("That backup is empty and the store is not. Nothing was changed. (Use --allow-empty if you mean it.)")
    db_file.parent.mkdir(parents=True, exist_ok=True)
    staged = db_file.with_name(db_file.name + ".restoring")
    staged.unlink(missing_ok=True)
    source = sqlite3.connect(f"file:{backup_file}?mode=ro", uri=True)
    try:
        with sqlite3.connect(staged) as target:
            source.backup(target)
    finally:
        source.close()
    _check_backup(staged)
    if db_file.exists():
        kept = db_file.with_name(db_file.name + ".before-restore")
        kept.unlink(missing_ok=True)
        db_file.replace(kept)
    for leftover in (Path(str(db_file) + "-wal"), Path(str(db_file) + "-shm")):
        leftover.unlink(missing_ok=True)
    staged.replace(db_file)
    connection = db.connect(db_file)
    try:
        db.init(connection)
        return counts(connection)
    finally:
        connection.close()
