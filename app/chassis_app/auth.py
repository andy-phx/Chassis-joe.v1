"""Accounts, passwords, sessions and agent keys. Secrets are stored only as hashes."""
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import struct
import time
from datetime import datetime, timedelta, timezone

from chassis_app.db import now, write
from chassis_app.store import Actor

log = logging.getLogger("chassis.auth")
SESSION_DAYS = 14
MAX_FAILED = 8
LOCK_MINUTES = 15
ROLES = {"admin", "editor", "agent"}
SCRYPT_N = 2 ** 16   # work factor for new password hashes; older hashes keep working


class AuthError(Exception):
    def __init__(self, message, status=401):
        super().__init__(message)
        self.status = status


def _scrypt(password, salt, n):
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=8, p=1, dklen=32, maxmem=256 * 1024 * 1024)


def _hash_password(password, salt=None):
    n = int(os.environ.get("CHASSIS_SCRYPT_N", SCRYPT_N))
    salt = salt or secrets.token_bytes(16)
    return f"scrypt${n}$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(_scrypt(password, salt, n)).decode()


def _check_password(password, stored):
    try:
        parts = stored.split("$")
        n, salt, digest = (2 ** 14, parts[1], parts[2]) if len(parts) == 3 else (int(parts[1]), parts[2], parts[3])
        return hmac.compare_digest(_scrypt(password, base64.b64decode(salt), n), base64.b64decode(digest))
    except (ValueError, AttributeError, TypeError, IndexError):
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
        _end_logins(connection, account_id)
    if not done:
        raise AuthError("No person with that id.", 404)


def set_active(connection, account_id, active):
    with write(connection):
        done = connection.execute("UPDATE accounts SET active = ?, updated_at = ? WHERE id = ?", (1 if active else 0, now(), account_id)).rowcount
        if not active:
            _end_logins(connection, account_id)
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
            "person_id": row["person_id"], "active": bool(row["active"]), "two_step": bool(row["totp_enabled"])}


# ---- two-step login: a six-digit code from an authenticator app (the standard TOTP scheme) ----
TICKET_MINUTES = 5
TICKET_TRIES = 6


def totp_code(secret, at=None, step=30):
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    counter = struct.pack(">Q", int((time.time() if at is None else at) // step))
    digest = hmac.new(key, counter, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    return f"{(struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def _totp_step(secret, code, after=None):
    """The time step a code belongs to, or None. A step at or before `after` was already used."""
    if not secret:
        return None
    code = re.sub(r"\s+", "", str(code or ""))
    current = int(time.time() // 30)
    for step in (current - 1, current, current + 1):
        if (after is None or step > after) and hmac.compare_digest(totp_code(secret, step * 30), code):
            return step
    return None


def _totp_ok(secret, code):
    return _totp_step(secret, code) is not None


def _end_logins(connection, account_id, *, sessions=True):
    """Call inside a write: drop half-finished sign-ins, and by default every open session."""
    connection.execute("DELETE FROM login_tickets WHERE account_id = ?", (account_id,))
    if sessions:
        connection.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))


def _later(minutes):
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def two_step_start(connection, account_id):
    """Make a new secret for the authenticator app. It only takes effect once a code is confirmed."""
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    with write(connection):
        row = connection.execute("SELECT email, totp_enabled FROM accounts WHERE id = ? AND kind = 'person'", (account_id,)).fetchone()
        if row is None:
            raise AuthError("No person with that id.", 404)
        if row["totp_enabled"]:
            raise AuthError("Two-step login is already on. Switch it off first to set it up again.", 409)
        connection.execute("UPDATE accounts SET totp_secret = ?, updated_at = ? WHERE id = ?", (secret, now(), account_id))
    return secret, f"otpauth://totp/Chassis:{row['email']}?secret={secret}&issuer=Chassis&digits=6&period=30"


def two_step_confirm(connection, account_id, code):
    """Switch two-step login on, and hand back one-time recovery codes."""
    row = connection.execute("SELECT totp_secret, totp_enabled FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if row is None or not row["totp_secret"] or row["totp_enabled"]:
        raise AuthError("Start the set-up first.", 400)
    step = _totp_step(row["totp_secret"], code)
    if step is None:
        raise AuthError("That code is not right. Check the time on your phone and try the newest code.", 400)
    codes = ["-".join(secrets.token_hex(10)[i:i + 5] for i in range(0, 20, 5)) for _ in range(8)]
    with write(connection):
        connection.execute("UPDATE accounts SET totp_enabled = 1, totp_last_step = ?, recovery_hashes = ?, updated_at = ? WHERE id = ?",
                           (step, json.dumps([_hash_token(c.replace("-", "")) for c in codes]), now(), account_id))
        _end_logins(connection, account_id)  # every open session got in on a password alone; all must sign in again with a code
    return codes


def two_step_off(connection, account_id):
    with write(connection):
        done = connection.execute("UPDATE accounts SET totp_enabled = 0, totp_secret = NULL, totp_last_step = NULL, recovery_hashes = NULL, "
                                  "updated_at = ? WHERE id = ? AND kind = 'person'", (now(), account_id)).rowcount
        _end_logins(connection, account_id, sessions=False)
    if not done:
        raise AuthError("No person with that id.", 404)


def _open_session(connection, account_id, *, strong=False):
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    with write(connection):
        connection.execute("DELETE FROM sessions WHERE expires_at < ?", (now(),))
        connection.execute("INSERT INTO sessions (token_hash, account_id, csrf, created_at, expires_at, strong) VALUES (?, ?, ?, ?, ?, ?)",
                           (_hash_token(token), account_id, csrf, now(), _later(SESSION_DAYS * 24 * 60), 1 if strong else 0))
    return token, csrf


def verify_two_step(connection, ticket, code):
    """The second step: trade a ticket and a code for a session.

    Everything happens inside one write, so two requests cannot both use the same ticket,
    and a code that has been used once is not accepted again.
    """
    code = re.sub(r"[\s-]+", "", str(code or "")).lower()
    problem = None
    with write(connection):
        row = connection.execute(
            "SELECT t.ticket_hash, t.tries, t.account_id, a.totp_secret, a.totp_enabled, a.totp_last_step, a.recovery_hashes, a.active "
            "FROM login_tickets t JOIN accounts a ON a.id = t.account_id WHERE t.ticket_hash = ? AND t.expires_at > ?",
            (_hash_token(ticket or ""), now())).fetchone()
        if row is None or not row["active"] or not row["totp_enabled"]:
            problem = "That sign-in attempt has expired. Start again."
        else:
            recovery = json.loads(row["recovery_hashes"] or "[]")
            used_recovery = _hash_token(code) in recovery
            step = None if used_recovery else _totp_step(row["totp_secret"], code, after=row["totp_last_step"])
            if not used_recovery and step is None:
                if row["tries"] + 1 >= TICKET_TRIES:
                    connection.execute("DELETE FROM login_tickets WHERE ticket_hash = ?", (row["ticket_hash"],))
                else:
                    connection.execute("UPDATE login_tickets SET tries = tries + 1 WHERE ticket_hash = ?", (row["ticket_hash"],))
                problem = "That code is not right, or it was already used. Wait for the next code and try again."
            else:
                if connection.execute("DELETE FROM login_tickets WHERE ticket_hash = ?", (row["ticket_hash"],)).rowcount != 1:
                    problem = "That sign-in attempt has expired. Start again."
                elif used_recovery:
                    recovery.remove(_hash_token(code))
                    connection.execute("UPDATE accounts SET recovery_hashes = ? WHERE id = ?", (json.dumps(recovery), row["account_id"]))
                else:
                    connection.execute("UPDATE accounts SET totp_last_step = ? WHERE id = ?", (step, row["account_id"]))
    if problem:
        log.warning("two-step sign-in failed")
        raise AuthError(problem)
    token, csrf = _open_session(connection, row["account_id"], strong=True)
    account = connection.execute("SELECT * FROM accounts WHERE id = ?", (row["account_id"],)).fetchone()
    return token, csrf, public_account(account)


def verify_password(connection, account_id, password):
    row = connection.execute("SELECT password_hash FROM accounts WHERE id = ? AND kind = 'person'", (account_id,)).fetchone()
    if row is None or not _check_password(password or "", row["password_hash"]):
        raise AuthError("Your password is not right.", 400)


def change_own_password(connection, account_id, current, new):
    row = connection.execute("SELECT password_hash FROM accounts WHERE id = ? AND kind = 'person'", (account_id,)).fetchone()
    if row is None or not _check_password(current or "", row["password_hash"]):
        raise AuthError("Your current password is not right.", 400)
    check_password_rules(new)
    with write(connection):
        connection.execute("UPDATE accounts SET password_hash = ?, updated_at = ? WHERE id = ?", (_hash_password(new), now(), account_id))
        _end_logins(connection, account_id)  # signed out everywhere, this browser included


def list_accounts(connection):
    return [public_account(row) for row in connection.execute("SELECT * FROM accounts ORDER BY kind, name")]


def login(connection, email, password):
    """Check a password and open a session. Repeated failures lock the account for a while."""
    if not isinstance(email, str) or not isinstance(password, str):
        raise AuthError("That email or password is not right.")
    email = email.strip().lower()
    row = connection.execute("SELECT * FROM accounts WHERE email = ? AND kind = 'person'", (email,)).fetchone()
    if row is None:
        _hash_password(password or "")  # spend the same time whether or not the account exists
        log.warning("failed sign-in for an unknown email")
        raise AuthError("That email or password is not right.")
    if row["locked_until"] and row["locked_until"] > now():
        raise AuthError("Too many tries. Wait 15 minutes, or ask an admin to reset your password.", 429)
    if not row["active"] or not _check_password(password or "", row["password_hash"]):
        with write(connection):
            connection.execute("UPDATE accounts SET failed_logins = failed_logins + 1 WHERE id = ?", (row["id"],))
            failed = connection.execute("SELECT failed_logins FROM accounts WHERE id = ?", (row["id"],)).fetchone()[0]
            locked = failed >= MAX_FAILED
            if locked:
                connection.execute("UPDATE accounts SET failed_logins = 0, locked_until = ? WHERE id = ?", (_later(LOCK_MINUTES), row["id"]))
        log.warning("failed sign-in for account %s%s", row["id"], " (now locked)" if locked else "")
        raise AuthError("That email or password is not right.")
    with write(connection):
        fresh = connection.execute("SELECT locked_until FROM accounts WHERE id = ?", (row["id"],)).fetchone()
        if fresh["locked_until"] and fresh["locked_until"] > now():  # locked by a guess that landed a moment ago
            raise AuthError("Too many tries. Wait 15 minutes, or ask an admin to reset your password.", 429)
        connection.execute("UPDATE accounts SET failed_logins = 0, locked_until = NULL WHERE id = ?", (row["id"],))
    if row["totp_enabled"]:
        ticket = secrets.token_urlsafe(32)
        with write(connection):
            connection.execute("DELETE FROM login_tickets WHERE expires_at < ? OR account_id = ?", (now(), row["id"]))
            connection.execute("INSERT INTO login_tickets (ticket_hash, account_id, expires_at) VALUES (?, ?, ?)",
                               (_hash_token(ticket), row["id"], _later(TICKET_MINUTES)))
        return None, None, {"two_step": True, "ticket": ticket}
    token, csrf = _open_session(connection, row["id"])
    return token, csrf, public_account(row)


def logout(connection, token):
    with write(connection):
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token or ""),))


def from_session(connection, token):
    """The signed-in account, its page token, and whether this session passed the second step."""
    if not token:
        return None
    row = connection.execute(
        "SELECT a.*, s.csrf AS csrf, s.strong AS strong, s.created_at AS signed_in_at FROM sessions s JOIN accounts a ON a.id = s.account_id "
        "WHERE s.token_hash = ? AND s.expires_at > ? AND a.active = 1", (_hash_token(token), now())).fetchone()
    if row is None:
        return None
    return public_account(row) | {"strong_session": bool(row["strong"]), "signed_in_at": row["signed_in_at"]}, row["csrf"]


def from_agent_key(connection, token):
    if not token:
        return None
    row = connection.execute("SELECT * FROM accounts WHERE token_hash = ? AND kind = 'agent' AND active = 1", (_hash_token(token),)).fetchone()
    return None if row is None else public_account(row)


def actor_for(account):
    return Actor(account["person_id"] or account["id"], account["name"], account["kind"])
