"""Reads and writes for every stored item, with history, undo and overwrite protection."""
import json
import re
from dataclasses import dataclass

from chassis_app.db import now, write

CARDS = "records"
COLLECTIONS = {CARDS, "users", "comments", "board_items", "layout", "homer_messages", "homer_summaries",
               "settings", "runs", "builder_messages"}
ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
MAX_DOC_BYTES = 256 * 1024


class StoreError(Exception):
    status = 400
    code = "invalid"

    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


class NotFound(StoreError):
    status, code = 404, "not_found"


class Conflict(StoreError):
    status, code = 409, "conflict"


@dataclass(frozen=True)
class Actor:
    id: str
    name: str
    kind: str = "person"  # person | agent | system


SYSTEM = Actor("system", "System", "system")


MAX_DEPTH = 32   # how deep an item's fields may nest. Deeper than this cannot be sent back to a browser safely.


def _too_deep(value, limit=MAX_DEPTH):
    """True if lists and named fields nest deeper than the limit. Walks without recursion."""
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, (dict, list)):
            if depth > limit:
                return True
            stack.extend((child, depth + 1) for child in (item.values() if isinstance(item, dict) else item))
    return False


def is_restricted(data):
    """A card marked restricted is for admins only. Capital letters, spaces and punctuation do not change that."""
    return isinstance(data, dict) and re.sub(r"[^a-z]", "", str(data.get("sensitivity") or "").lower()) == "restricted"


def sealed_cards(connection):
    """Ids of cards that are for admins only, together with everything linked to them
    (comments, step runs, sticky notes, Homer chats, history).

    A card is sealed if it is restricted, if it sits anywhere under a restricted card, or if
    its venture is restricted. A card that was removed stays sealed if it, or the card it sat
    under, was ever restricted: removing a card must not open up its past, and nobody but an
    admin may bring that id back.
    """
    live, gone = {}, set()
    for row in connection.execute("SELECT id, data, deleted FROM docs WHERE collection = ?", (CARDS,)):
        if row["deleted"]:
            gone.add(row["id"])
        else:
            live[row["id"]] = json.loads(row["data"])
    sealed = {card_id for card_id, data in live.items() if is_restricted(data)}
    past = {}   # removed cards: every parent and venture they ever had
    if gone:
        for row in connection.execute("SELECT doc_id, before, after FROM history WHERE collection = ?", (CARDS,)):
            if row["doc_id"] in gone:
                for text in (row["before"], row["after"]):
                    data = json.loads(text) if text else None
                    if is_restricted(data):
                        sealed.add(row["doc_id"])
                    if isinstance(data, dict):
                        past.setdefault(row["doc_id"], set()).update(v for v in (data.get("parent"), data.get("venture")) if isinstance(v, str))
    changed = True
    while changed:   # spread downwards: anything under a sealed card, or in a sealed venture, is sealed
        changed = False
        for card_id, data in live.items():
            if card_id not in sealed and (data.get("parent") in sealed or data.get("venture") in sealed):
                sealed.add(card_id)
                changed = True
        for card_id, above in past.items():
            if card_id not in sealed and above & sealed:
                sealed.add(card_id)
                changed = True
    return sealed


LINK_FIELDS = ("card_id", "scope", "venture", "record_id", "source", "target")


def linked_to(data, card_ids):
    """True if an item that is not a card (a comment, run, sticky note, Homer chat) belongs to one of these cards."""
    if not isinstance(data, dict) or not card_ids:
        return False
    return any(isinstance(data.get(name), str) and data[name] in card_ids for name in LINK_FIELDS)


def _check_names(collection, doc_id):
    if collection not in COLLECTIONS:
        raise NotFound(f"Unknown collection: {collection}")
    if not isinstance(doc_id, str) or not ID_PATTERN.match(doc_id):
        raise StoreError("Ids use letters, numbers, dot, dash, underscore or colon, up to 160 characters.")


def _check_card(connection, data, *, check_parent=True):
    """Cards are flexible. Only an id, a kind and a title are required."""
    title = data.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > 300:
        raise StoreError("A card needs a title of 1 to 300 characters.", field="title")
    kind = data.get("type")
    if not isinstance(kind, str) or not re.match(r"^[a-z][a-z0-9_-]{0,39}$", kind):
        raise StoreError("A card kind is a short lowercase word, such as venture, initiative or task.", field="type")
    for name in ("owner", "next_step", "status", "notes", "body", "blocker_reason", "due_at", "color"):
        if data.get(name) is not None and not isinstance(data[name], str):
            raise StoreError(f"{name} must be text or empty.", field=name)
    for name in ("tags", "depends_on"):
        value = data.get(name)
        if value is None:
            continue
        if not isinstance(value, list) or len(value) > 100 or not all(isinstance(v, str) and 0 < len(v) <= 160 for v in value):
            raise StoreError(f"{name} must be a list of up to 100 short text values.", field=name)
    if data.get("fields") is not None and not isinstance(data["fields"], dict):
        raise StoreError("fields must hold named custom fields.", field="fields")
    parent = data.get("parent")
    if parent is not None:
        if not isinstance(parent, str):
            raise StoreError("parent must be a card id or empty.", field="parent")
        if parent == data.get("id"):
            raise StoreError("A card cannot sit under itself.", field="parent")
        if check_parent:
            row = connection.execute("SELECT deleted FROM docs WHERE collection = ? AND id = ?", (CARDS, parent)).fetchone()
            if row is None or row["deleted"]:
                raise StoreError("That parent card does not exist.", field="parent")


def _row(connection, collection, doc_id):
    return connection.execute("SELECT * FROM docs WHERE collection = ? AND id = ?", (collection, doc_id)).fetchone()


def _public(row):
    return {"collection": row["collection"], "id": row["id"], "version": row["version"], "deleted": bool(row["deleted"]),
            "archived": bool(row["archived"]), "seq": row["seq"], "updated_at": row["updated_at"],
            "data": None if row["deleted"] else json.loads(row["data"])}


def _record(connection, collection, doc_id, op, before, after, actor, undoes=None):
    cursor = connection.execute(
        "INSERT INTO history (collection, doc_id, op, before, after, actor_id, actor_name, actor_kind, at, undoes) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (collection, doc_id, op, None if before is None else json.dumps(before), None if after is None else json.dumps(after),
         actor.id, actor.name, actor.kind, now(), undoes))
    return cursor.lastrowid


def _save(connection, collection, doc_id, data, version, actor, op, before, *, created_at=None, undoes=None):
    stamp = now()
    data = dict(data)
    data["id"] = data.get("id") or doc_id
    data["version"] = version
    data["updated_at"] = stamp
    data["updated_by"] = actor.name
    data.setdefault("created_at", created_at or stamp)
    # Whatever is stored must be sendable to every browser again. A number that is not a real
    # number, or half of a character, would make every later sync fail for everyone.
    if _too_deep(data):
        raise StoreError(f"That item nests its fields more than {MAX_DEPTH} levels deep.")
    try:
        encoded = json.dumps(data, ensure_ascii=False, allow_nan=False)
        encoded.encode("utf-8")
    except (ValueError, RecursionError):
        raise StoreError("That item holds a value that cannot be saved: a number that is not a real number, or broken text.")
    if len(encoded.encode()) > MAX_DOC_BYTES:
        raise StoreError("That item is too large to save.")
    seq = _record(connection, collection, doc_id, op, before, data, actor, undoes)
    connection.execute(
        "INSERT INTO docs (collection, id, data, version, deleted, archived, created_at, updated_at, updated_by, seq) "
        "VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?) "
        "ON CONFLICT (collection, id) DO UPDATE SET data = excluded.data, version = excluded.version, deleted = 0, "
        "archived = excluded.archived, updated_at = excluded.updated_at, updated_by = excluded.updated_by, seq = excluded.seq",
        (collection, doc_id, encoded, version, 1 if data.get("archived") else 0, data["created_at"], stamp, actor.id, seq))
    return _public(_row(connection, collection, doc_id))


def get(connection, collection, doc_id):
    _check_names(collection, doc_id)
    row = _row(connection, collection, doc_id)
    if row is None or row["deleted"]:
        raise NotFound("That item does not exist.")
    return _public(row)


def list_docs(connection, collection, *, include_archived=False):
    if collection not in COLLECTIONS:
        raise NotFound(f"Unknown collection: {collection}")
    sql = "SELECT * FROM docs WHERE collection = ? AND deleted = 0"
    if not include_archived:
        sql += " AND archived = 0"
    return [_public(row) for row in connection.execute(sql + " ORDER BY id", (collection,))]


def latest_seq(connection):
    return connection.execute("SELECT COALESCE(MAX(seq), 0) AS seq FROM history").fetchone()["seq"]


def changes_since(connection, since):
    """Everything that changed after a point, so an open screen can catch up."""
    rows = connection.execute("SELECT * FROM docs WHERE seq > ? ORDER BY seq", (since,)).fetchall()
    return {"seq": latest_seq(connection), "changes": [_public(row) for row in rows]}


def put(connection, collection, doc_id, data, actor, *, expected_version=None, check_parent=True):
    """Create an item, or replace one that exists."""
    _check_names(collection, doc_id)
    if not isinstance(data, dict):
        raise StoreError("An item is a set of named fields.")
    if data.get("id") not in (None, doc_id):
        raise StoreError("The id inside the item must match its address.")
    with write(connection):
        row = _row(connection, collection, doc_id)
        exists = row is not None and not row["deleted"]
        stored = row["version"] if row is not None else 0
        before = json.loads(row["data"]) if exists else None
        claimed = data.get("version") if isinstance(data.get("version"), int) else None
        if exists:
            if expected_version is not None and expected_version != stored:
                raise Conflict("This item changed before your save landed. Reload to see the latest.", current_version=stored, latest=before)
            if expected_version is None and claimed is not None and claimed not in (stored + 1,):
                raise Conflict("This item changed before your save landed. Reload to see the latest.", current_version=stored, latest=before)
        elif expected_version not in (None, 0):
            raise Conflict("That item no longer exists.", current_version=0)
        merged = dict(data) | {"id": doc_id}
        if collection == CARDS:
            _check_card(connection, merged, check_parent=check_parent)
        return _save(connection, collection, doc_id, merged, stored + 1, actor, "update" if exists else "create", before,
                     created_at=(before or {}).get("created_at"))


def patch(connection, collection, doc_id, changes, actor, *, expected_version=None):
    """Change some fields of an item and keep the rest."""
    _check_names(collection, doc_id)
    if not isinstance(changes, dict) or not changes:
        raise StoreError("Send at least one field to change.")
    with write(connection):
        row = _row(connection, collection, doc_id)
        if row is None or row["deleted"]:
            raise NotFound("That item does not exist.")
        stored, before = row["version"], json.loads(row["data"])
        claimed = changes.get("version") if isinstance(changes.get("version"), int) else None
        if expected_version is None and claimed is not None:
            expected_version = claimed - 1
        if expected_version is not None and expected_version != stored:
            raise Conflict("This item changed before your save landed. Reload to see the latest.", current_version=stored, latest=before)
        merged = before | {key: value for key, value in changes.items() if key not in ("id", "created_at")}
        if collection == CARDS:
            _check_card(connection, merged)
        return _save(connection, collection, doc_id, merged, stored + 1, actor, "update", before, created_at=before.get("created_at"))


def delete(connection, collection, doc_id, actor, *, expected_version=None):
    """Remove an item from the board. Its last content stays in the history."""
    _check_names(collection, doc_id)
    with write(connection):
        row = _row(connection, collection, doc_id)
        if row is None or row["deleted"]:
            raise NotFound("That item does not exist.")
        if expected_version is not None and expected_version != row["version"]:
            raise Conflict("This item changed before your delete landed.", current_version=row["version"])
        before = json.loads(row["data"])
        seq = _record(connection, collection, doc_id, "delete", before, None, actor)
        connection.execute("UPDATE docs SET deleted = 1, archived = 0, data = '{}', version = version + 1, updated_at = ?, "
                           "updated_by = ?, seq = ? WHERE collection = ? AND id = ?", (now(), actor.id, seq, collection, doc_id))
        return _public(_row(connection, collection, doc_id))


def descendants(connection, card_id):
    cards = {row["id"]: json.loads(row["data"]) for row in
             connection.execute("SELECT id, data FROM docs WHERE collection = ? AND deleted = 0", (CARDS,))}
    found, queue = [], [card_id]
    while queue:
        current = queue.pop()
        for other_id, data in cards.items():
            if data.get("parent") == current and other_id not in found:
                found.append(other_id)
                queue.append(other_id)
    return found


def set_archived(connection, card_id, archived, actor):
    """Hide a card and everything under it, or bring the same set back."""
    _check_names(CARDS, card_id)
    with write(connection):
        row = _row(connection, CARDS, card_id)
        if row is None or row["deleted"]:
            raise NotFound("That card does not exist.")
        changed = []
        for target in [card_id, *descendants(connection, card_id)]:
            target_row = _row(connection, CARDS, target)
            before = json.loads(target_row["data"])
            if archived and before.get("archived"):
                continue
            if not archived and (not before.get("archived") or before.get("archived_with") != card_id):
                continue
            after = dict(before)
            if archived:
                after |= {"archived": True, "archived_at": now(), "archived_by": actor.name, "archived_with": card_id}
            else:
                for key in ("archived", "archived_at", "archived_by", "archived_with"):
                    after.pop(key, None)
            changed.append(_save(connection, CARDS, target, after, target_row["version"] + 1, actor,
                                 "archive" if archived else "unarchive", before, created_at=before.get("created_at")))
        return changed


def history(connection, *, collection=None, doc_id=None, limit=50, before_seq=None):
    sql, args = "SELECT * FROM history WHERE 1 = 1", []
    if collection:
        sql, args = sql + " AND collection = ?", args + [collection]
    if doc_id:
        sql, args = sql + " AND doc_id = ?", args + [doc_id]
    if before_seq:
        sql, args = sql + " AND seq < ?", args + [before_seq]
    rows = connection.execute(sql + " ORDER BY seq DESC LIMIT ?", args + [max(1, min(int(limit), 500))]).fetchall()
    return [{"seq": r["seq"], "collection": r["collection"], "id": r["doc_id"], "op": r["op"], "at": r["at"],
             "actor": {"id": r["actor_id"], "name": r["actor_name"], "kind": r["actor_kind"]}, "undoes": r["undoes"],
             "before": json.loads(r["before"]) if r["before"] else None,
             "after": json.loads(r["after"]) if r["after"] else None} for r in rows]


def undo(connection, seq, actor):
    """Put an item back to how it was before one change, if nothing has changed it since."""
    with write(connection):
        entry = connection.execute("SELECT * FROM history WHERE seq = ?", (seq,)).fetchone()
        if entry is None:
            raise NotFound("That change does not exist.")
        collection, doc_id = entry["collection"], entry["doc_id"]
        row = _row(connection, collection, doc_id)
        if row is None or row["seq"] != seq:
            raise Conflict("That item has changed again since. Undo the newer change first.", current_seq=row["seq"] if row else None)
        before = json.loads(entry["before"]) if entry["before"] else None
        current = None if row["deleted"] else json.loads(row["data"])
        if before is None:
            new_seq = _record(connection, collection, doc_id, "delete", current, None, actor, undoes=seq)
            connection.execute("UPDATE docs SET deleted = 1, archived = 0, data = '{}', version = version + 1, updated_at = ?, "
                               "updated_by = ?, seq = ? WHERE collection = ? AND id = ?", (now(), actor.id, new_seq, collection, doc_id))
            return _public(_row(connection, collection, doc_id))
        return _save(connection, collection, doc_id, before, row["version"] + 1, actor, "undo", current,
                     created_at=before.get("created_at"), undoes=seq)


def was_visible_since(connection, collection, doc_id, since, hidden):
    """Could a non-admin have had this item on screen before the changes made after `since`?

    A card: yes, if one of those changes started from a version that was not restricted.
    Anything else (a comment, a note): yes, if it existed before one of those changes; it was
    visible until its card was sealed.
    """
    for row in connection.execute("SELECT before FROM history WHERE collection = ? AND doc_id = ? AND seq > ?", (collection, doc_id, since)):
        before = json.loads(row["before"]) if row["before"] else None
        if before is None:
            continue
        if collection != CARDS:
            return True
        if not is_restricted(before) and before.get("parent") not in hidden and before.get("venture") not in hidden:
            return True
    return False


def search_cards(connection, text, *, limit=25, allowed=None):
    """`allowed` decides which cards this person may see. It is applied BEFORE the limit, so the
    number of results never says anything about cards the person cannot see."""
    needle = (text or "").strip().casefold()
    hits = []
    for doc in list_docs(connection, CARDS):
        if allowed is not None and not allowed(doc):
            continue
        data = doc["data"]
        haystack = " ".join(str(data.get(k) or "") for k in ("title", "next_step", "notes", "body", "owner")) + " " + " ".join(data.get("tags") or [])
        if not needle or needle in haystack.casefold():
            hits.append(doc)
        if len(hits) >= limit:
            break
    return hits
