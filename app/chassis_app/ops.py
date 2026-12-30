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
            cleaned[name].append((str(doc_id), data))
    return cleaned


def import_export(connection, path, *, allow_existing=False):
    """Load an export into an empty store and return the counts written per collection."""
    export = read_export(path)
    if not allow_existing and connection.execute("SELECT 1 FROM docs LIMIT 1").fetchone():
        raise ValueError("This store already has items. Import into an empty store, or pass --allow-existing.")
    counts = {}
    for name in sorted(export):
        for doc_id, data in export[name]:
            data = {key: value for key, value in data.items() if key != "version"}
            if name == store.CARDS:
                data.setdefault("type", "task")
            store.put(connection, name, doc_id, data, IMPORTER, check_parent=False)
        counts[name] = len(export[name])
    problems = verify_cards(connection)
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


def restore(backup_file, db_file):
    """Replace the store with a backup. Stop Chassis first."""
    backup_file, db_file = Path(backup_file), Path(db_file)
    source = sqlite3.connect(backup_file)
    try:
        if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("That backup file is damaged.")
        db_file.parent.mkdir(parents=True, exist_ok=True)
        for leftover in (db_file, Path(str(db_file) + "-wal"), Path(str(db_file) + "-shm")):
            leftover.unlink(missing_ok=True)
        with sqlite3.connect(db_file) as target:
            source.backup(target)
    finally:
        source.close()
    connection = db.connect(db_file)
    try:
        db.init(connection)
        return counts(connection)
    finally:
        connection.close()
