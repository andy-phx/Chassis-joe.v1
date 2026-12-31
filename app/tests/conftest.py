import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["CHASSIS_INSECURE_COOKIE"] = "1"
os.environ["CHASSIS_SCRYPT_N"] = "4096"   # fast password hashing for tests; the default is checked in test_logins

from chassis_app import auth  # noqa: E402
from chassis_app.api import create_app, ensure_person_card  # noqa: E402

PASSWORD = "correct-horse-battery-1"


class Signed:
    """A browser signed in as one person. Pass two_step=<secret> for an account with two-step login."""

    def __init__(self, app, email, password=PASSWORD, two_step=None):
        self.client = TestClient(app)
        reply = self.client.post("/api/login", json={"email": email, "password": password})
        assert reply.status_code == 200, reply.text
        if two_step:
            assert reply.json()["two_step"] is True
            reply = self.client.post("/api/login/verify", json={"ticket": reply.json()["ticket"], "code": next_code(two_step)})
            assert reply.status_code == 200, reply.text
        self.csrf = reply.json()["csrf"]
        self.account = reply.json()["account"]

    def get(self, path, **kw):
        return self.client.get(path, **kw)

    def send(self, method, path, json=None):
        return self.client.request(method, path, json=json, headers={"X-Chassis-CSRF": self.csrf})


@pytest.fixture
def web(tmp_path):
    folder = tmp_path / "web"
    (folder / "static").mkdir(parents=True)
    (folder / "index.html").write_text("<!doctype html><title>Chassis</title>")
    (folder / "login.html").write_text("<!doctype html><title>Sign in</title>")
    (folder / "manage.html").write_text("<!doctype html><title>Manage</title>")
    (folder / "builder.html").write_text("<!doctype html><title>Builder</title>")
    return folder


@pytest.fixture
def app(tmp_path, web):
    return create_app(tmp_path / "chassis.db", web)


@pytest.fixture
def connection(app):
    return app.state.connection


def next_code(secret):
    """The code for the next 30-second step. A code is accepted once, so a test that has just
    used the current one asks for the next (the server accepts one step either side)."""
    return auth.totp_code(secret, at=time.time() + 30)


def add_person(connection, name, email, role):
    account_id = auth.create_person(connection, name=name, email=email, role=role, password=PASSWORD)
    ensure_person_card(connection, account_id, name=name, email=email, role_label="Member")
    return account_id


@pytest.fixture
def people(app, connection):
    add_person(connection, "Avery Admin", "avery@example.test", "admin")
    add_person(connection, "Eden Editor", "eden@example.test", "editor")
    return Signed(app, "avery@example.test"), Signed(app, "eden@example.test")


@pytest.fixture
def admin(people):
    return people[0]


@pytest.fixture
def editor(people):
    return people[1]


def card(**fields):
    return {"data": {"type": "venture", "title": "Cedar Rentals"} | fields}


def turn_on_two_step(connection, account_id):
    """Switch two-step login on for an account and return its secret."""
    secret, _ = auth.two_step_start(connection, account_id)
    auth.two_step_confirm(connection, account_id, auth.totp_code(secret))
    return secret
