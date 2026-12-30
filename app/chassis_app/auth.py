"""Accounts, passwords, sessions and agent keys. Secrets are stored only as hashes."""
import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from chassis_app.db import now, write
from chassis_app.store import Actor

SESSION_DAYS = 14
MAX_FAILED = 8
LOCK_MINUTES = 15
ROLES = {"admin", "editor", "agent"}
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32}


class AuthError(Exception):
    def __init__(self, message, status=401):
        super().__init__(message)
        self.status = status


def _hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def _check_password(password, stored):
    try:
        _, salt, digest = stored.split("$")
        expected = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), **SCRYPT)
        return hmac.compare_digest(expected, base64.b64decode(digest))
    except (ValueError, AttributeError, TypeError):
        return False


def _hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "account"


def check_password_rules(password):
    if not isinstance(password, str) or len(password) < 12:
        raise AuthError("Use a password of at least 12 characters.", 400)


def create_person(connection, *, name, email, role, password, person_id=None):
    if role not in ("admin", "editor"):
        raise AuthError("A person is an admin or an editor.", 400)
    email = email.strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise AuthError("That email address does not look right.", 400)
    check_password_rules(password)
    account_id = "acct-" + _slug(name) + "-" + secrets.token_hex(3)
    with write(connection):
        if connection.execute("SELECT 1 FROM accounts WHERE email = ?", (email,)).fetchone():
            raise AuthError("An account with that email already exists.", 409)
        connection.execute(
            "INSERT INTO accounts (id, kind, role, name, email, person_id, password_hash, created_at, updated_at) "
            "VALUES (?, 'person', ?, ?, ?, ?, ?, ?, ?)",
            (account_id, role, name.strip(), email, person_id, _hash_password(password), now(), now()))
    return account_id


def create_agent(connection, *, name):
    """Returns the account id and its key. The key is shown once and never stored in the clear."""
    account_id = "agent-" + _slug(name)
    token = "chs_" + secrets.token_urlsafe(32)
    with write(connection):
        if connection.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
            raise AuthError("An agent with that name already exists.", 409)
        connection.execute(
            "INSERT INTO accounts (id, kind, role, name, token_hash, created_at, updated_at) VALUES (?, 'agent', 'agent', ?, ?, ?, ?)",
            (account_id, name.strip(), _hash_token(token), now(), now()))
    return account_id, token


def rotate_agent_key(connection, account_id):
    token = "chs_" + secrets.token_urlsafe(32)
    with write(connection):
        done = connection.execute("UPDATE accounts SET token_hash = ?, updated_at = ? WHERE id = ? AND kind = 'agent'",
                                  (_hash_token(token), now(), account_id)).rowcount
    if not done:
        raise AuthError("No agent with that id.", 404)
    return token


def set_password(connection, account_id, password):
    check_password_rules(password)
    with write(connection):
        done = connection.execute("UPDATE accounts SET password_hash = ?, failed_logins = 0, locked_until = NULL, updated_at = ? "
                                  "WHERE id = ? AND kind = 'person'", (_hash_password(password), now(), account_id)).rowcount
        connection.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
    if not done:
        raise AuthError("No person with that id.", 404)


def set_active(connection, account_id, active):
    with write(connection):
        done = connection.execute("UPDATE accounts SET active = ?, updated_at = ? WHERE id = ?", (1 if active else 0, now(), account_id)).rowcount
        if not active:
            connection.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
    if not done:
        raise AuthError("No account with that id.", 404)


def set_role(connection, account_id, role):
    if role not in ("admin", "editor"):
        raise AuthError("A person is an admin or an editor.", 400)
    with write(connection):
        done = connection.execute("UPDATE accounts SET role = ?, updated_at = ? WHERE id = ? AND kind = 'person'", (role, now(), account_id)).rowcount
    if not done:
        raise AuthError("No person with that id.", 404)


def public_account(row):
    return {"id": row["id"], "kind": row["kind"], "role": row["role"], "name": row["name"], "email": row["email"],
            "person_id": row["person_id"], "active": bool(row["active"])}


def list_accounts(connection):
    return [public_account(row) for row in connection.execute("SELECT * FROM accounts ORDER BY kind, name")]


def login(connection, email, password):
    """Check a password and open a session. Repeated failures lock the account for a while."""
    email = (email or "").strip().lower()
    row = connection.execute("SELECT * FROM accounts WHERE email = ? AND kind = 'person'", (email,)).fetchone()
    if row is None:
        _hash_password(password or "")  # spend the same time whether or not the account exists
        raise AuthError("That email or password is not right.")
    if row["locked_until"] and row["locked_until"] > now():
        raise AuthError("Too many tries. Wait 15 minutes, or ask an admin to reset your password.", 429)
    if not row["active"] or not _check_password(password or "", row["password_hash"]):
        with write(connection):
            failed = row["failed_logins"] + 1
            locked = None
            if failed >= MAX_FAILED:
                locked = (datetime.now(timezone.utc) + timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
                failed = 0
            connection.execute("UPDATE accounts SET failed_logins = ?, locked_until = ? WHERE id = ?", (failed, locked, row["id"]))
        raise AuthError("That email or password is not right.")
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    with write(connection):
        connection.execute("UPDATE accounts SET failed_logins = 0, locked_until = NULL WHERE id = ?", (row["id"],))
        connection.execute("DELETE FROM sessions WHERE expires_at < ?", (now(),))
        connection.execute("INSERT INTO sessions (token_hash, account_id, csrf, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
                           (_hash_token(token), row["id"], csrf, now(), expires))
    return token, csrf, public_account(row)


def logout(connection, token):
    with write(connection):
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token or ""),))


def from_session(connection, token):
    if not token:
        return None
    row = connection.execute(
        "SELECT a.*, s.csrf AS csrf FROM sessions s JOIN accounts a ON a.id = s.account_id "
        "WHERE s.token_hash = ? AND s.expires_at > ? AND a.active = 1", (_hash_token(token), now())).fetchone()
    return None if row is None else (public_account(row), row["csrf"])


def from_agent_key(connection, token):
    if not token:
        return None
    row = connection.execute("SELECT * FROM accounts WHERE token_hash = ? AND kind = 'agent' AND active = 1", (_hash_token(token),)).fetchone()
    return None if row is None else public_account(row)


def actor_for(account):
    return Actor(account["person_id"] or account["id"], account["name"], account["kind"])
