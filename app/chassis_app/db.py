"""SQLite connection and schema. One file holds everything Chassis stores."""
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- Every stored item (card, comment, sticky note, layout, chat message) is one row.
CREATE TABLE IF NOT EXISTS docs (
  collection TEXT NOT NULL,
  id         TEXT NOT NULL,
  data       TEXT NOT NULL,
  version    INTEGER NOT NULL,
  deleted    INTEGER NOT NULL DEFAULT 0,
  archived   INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  updated_by TEXT,
  seq        INTEGER NOT NULL,
  PRIMARY KEY (collection, id)
);
CREATE INDEX IF NOT EXISTS docs_seq ON docs (seq);

-- One row per change, with who made it and the content before and after.
CREATE TABLE IF NOT EXISTS history (
  seq        INTEGER PRIMARY KEY AUTOINCREMENT,
  collection TEXT NOT NULL,
  doc_id     TEXT NOT NULL,
  op         TEXT NOT NULL,
  before     TEXT,
  after      TEXT,
  actor_id   TEXT NOT NULL,
  actor_name TEXT NOT NULL,
  actor_kind TEXT NOT NULL,
  at         TEXT NOT NULL,
  undoes     INTEGER
);
CREATE INDEX IF NOT EXISTS history_doc ON history (collection, doc_id, seq);

CREATE TABLE IF NOT EXISTS accounts (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL CHECK (kind IN ('person', 'agent')),
  role          TEXT NOT NULL CHECK (role IN ('admin', 'editor', 'agent')),
  name          TEXT NOT NULL,
  email         TEXT UNIQUE,
  person_id     TEXT,
  password_hash TEXT,
  token_hash    TEXT,
  active        INTEGER NOT NULL DEFAULT 1,
  failed_logins INTEGER NOT NULL DEFAULT 0,
  locked_until  TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
  csrf       TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

-- A password that was right, waiting for the second step.
CREATE TABLE IF NOT EXISTS login_tickets (
  ticket_hash TEXT PRIMARY KEY,
  account_id  TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
  tries       INTEGER NOT NULL DEFAULT 0,
  expires_at  TEXT NOT NULL
);

-- AI use per lane, per month.
CREATE TABLE IF NOT EXISTS lane_usage (
  month         TEXT NOT NULL,
  lane          TEXT NOT NULL,
  calls         INTEGER NOT NULL DEFAULT 0,
  input_tokens  INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (month, lane)
);

CREATE TABLE IF NOT EXISTS ai_usage (
  month         TEXT PRIMARY KEY,
  calls         INTEGER NOT NULL DEFAULT 0,
  input_tokens  INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def db_path() -> Path:
    return Path(os.environ.get("CHASSIS_DB", "data/chassis.db")).resolve()


class Connections:
    """One SQLite connection per thread, behind a single object.

    The web server answers requests on several threads. Sharing one connection between
    them would let two requests mix their writes, so each thread gets its own.
    """

    def __init__(self, path):
        self.path = Path(path)
        self._local = threading.local()
        self._all, self._lock = [], threading.Lock()

    def _get(self):
        connection = getattr(self._local, "connection", None)
        if connection is None:
            connection = sqlite3.connect(self.path, timeout=15, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA synchronous=NORMAL")
            self._local.connection = connection
            with self._lock:
                self._all.append(connection)
        return connection

    def __getattr__(self, name):
        return getattr(self._get(), name)

    def close(self):
        connection = getattr(self._local, "connection", None)
        if connection is not None:
            connection.close()
            self._local.connection = None


class NoStore(RuntimeError):
    pass


def connect(path: Path | str | None = None, *, must_exist: bool = False) -> Connections:
    """Open the store. With must_exist, a wrong path is an error and never quietly becomes a new, empty store."""
    path = Path(path) if path else db_path()
    if must_exist:
        problem = f"There is no Chassis store at {path}. Check CHASSIS_DB. (A new store is made with: chassisctl init)"
        if not path.is_file() or path.stat().st_size == 0:
            raise NoStore(problem)
        try:
            look = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                tables = {row[0] for row in look.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            finally:
                look.close()
        except sqlite3.DatabaseError:
            raise NoStore(problem)
        if not {"docs", "history", "accounts"} <= tables:
            raise NoStore(problem)
    path.parent.mkdir(parents=True, exist_ok=True)
    return Connections(path)


# Columns added after the first version. Additions only, so an older release still runs.
ADDED_COLUMNS = {
    "accounts": {"totp_secret": "TEXT", "totp_enabled": "INTEGER NOT NULL DEFAULT 0", "recovery_hashes": "TEXT", "totp_last_step": "INTEGER"},
    # strong = this session passed the second step (a code), not just a password
    "sessions": {"strong": "INTEGER NOT NULL DEFAULT 0"},
}


def init(connection) -> None:
    connection.executescript(SCHEMA)
    for table, columns in ADDED_COLUMNS.items():
        present = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns.items():
            if name not in present:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
    row = connection.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if row is None:
        connection.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
    elif int(row["value"]) < SCHEMA_VERSION:
        connection.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(SCHEMA_VERSION),))


@contextmanager
def write(connection):
    """One writer at a time. Everything inside either all lands or none of it does."""
    if connection.in_transaction:   # already inside a write: join it, so the outer one decides
        yield connection
        return
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    else:
        connection.execute("COMMIT")
