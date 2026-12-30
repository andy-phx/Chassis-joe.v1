import shutil
import sys
import time
from pathlib import Path

import pytest

from chassis_app import db, release, store
from chassis_app.builder import create_builder_app
from conftest import PASSWORD, Signed, add_person

APP_DIR = Path(__file__).resolve().parent.parent

AGENT = '''import sys, pathlib
prompt = sys.argv[-1]
if "explode" in prompt:
    pathlib.Path("half_done.py").write_text("x = 1\\n")
    sys.exit("the agent crashed")
if "break the app" in prompt:
    pathlib.Path("chassis_app/api.py").write_text("raise RuntimeError('broken')\\n")
elif "nothing" not in prompt:
    pathlib.Path("chassis_app/priority.py").write_text("FIELD = 'priority'  # " + prompt + "\\n")
print("Done: " + prompt)
'''


@pytest.fixture
def builder(tmp_path, monkeypatch):
    root = tmp_path / "srv"
    code = root / "dev" / "code"
    shutil.copytree(APP_DIR / "chassis_app", code / "chassis_app", ignore=shutil.ignore_patterns("__pycache__"))
    web = code / "web" / "dist"
    (web / "static").mkdir(parents=True)
    for name in ("login.html", "index.html", "manage.html", "builder.html"):
        (web / name).write_text(f"<title>{name}</title>")
    agent = tmp_path / "agent.py"
    agent.write_text(AGENT)
    monkeypatch.setenv("CHASSIS_BUILDER_COMMAND", f"{sys.executable} {agent}")
    release.promote(root)
    prod_db = root / "prod" / "data" / "chassis.db"
    app = create_builder_app(prod_db, root, web)
    connection = app.state.connection
    add_person(connection, "Avery Admin", "avery@example.test", "admin")
    add_person(connection, "Eden Editor", "eden@example.test", "editor")
    store.put(connection, "records", "venture-cedar", {"type": "venture", "title": "Cedar Rentals"}, store.SYSTEM)
    return app, root, code


def ask(admin, text):
    assert admin.send("POST", "/api/builder/prompt", {"text": text}).status_code == 200
    for _ in range(100):
        thread = admin.get("/api/builder/thread").json()
        if not thread["running"]:
            return thread
        time.sleep(0.1)
    raise AssertionError("the builder never finished")


def test_a_prompt_changes_dev_saves_a_version_and_leaves_prod_alone(builder):
    app, root, code = builder
    admin = Signed(app, "avery@example.test")
    before_prod = release.status(root)["current"]
    thread = ask(admin, "add a Priority field to task cards")
    user, reply = thread["messages"][-2:]
    assert user["role"] == "user" and user["updated_by"] == "Avery Admin"
    assert reply["status"] == "done" and reply["files"] == ["chassis_app/priority.py"] and reply["change_version"] == thread["dev_version"]
    assert (code / "chassis_app" / "priority.py").exists()
    assert release.status(root)["current"] == before_prod
    assert not (root / "prod" / "current" / "chassis_app" / "priority.py").exists()


def test_promote_then_back_from_the_builder(builder):
    app, root, code = builder
    admin = Signed(app, "avery@example.test")
    first = release.status(root)["current"]
    ask(admin, "add a Priority field to task cards")
    promoted = admin.send("POST", "/api/builder/promote")
    assert promoted.status_code == 200, promoted.text
    assert (root / "prod" / "current" / "chassis_app" / "priority.py").exists()
    went = admin.send("POST", "/api/builder/back")
    assert went.status_code == 200 and went.json()["release"] == first
    assert not (root / "prod" / "current" / "chassis_app" / "priority.py").exists()
    cards = db.connect(root / "prod" / "data" / "chassis.db")
    assert store.get(cards, "records", "venture-cedar")["data"]["title"] == "Cedar Rentals"


def test_a_change_that_breaks_the_app_is_refused_at_promote_and_the_builder_keeps_working(builder):
    app, root, code = builder
    admin = Signed(app, "avery@example.test")
    first = release.status(root)["current"]
    ask(admin, "break the app please")
    refused = admin.send("POST", "/api/builder/promote")
    assert refused.status_code == 409 and release.status(root)["current"] == first
    undone = admin.send("POST", "/api/builder/undo-dev")
    assert undone.status_code == 200, undone.text
    assert "create_app" in (code / "chassis_app" / "api.py").read_text()
    assert admin.send("POST", "/api/builder/promote").status_code == 200
    assert admin.get("/api/builder/thread").status_code == 200


def test_an_agent_that_crashes_leaves_dev_exactly_as_it_was(builder):
    app, root, code = builder
    admin = Signed(app, "avery@example.test")
    ask(admin, "add a Priority field")
    version = admin.get("/api/builder/thread").json()["dev_version"]
    thread = ask(admin, "explode halfway")
    assert thread["messages"][-1]["status"] == "failed" and thread["dev_version"] == version
    assert not (code / "half_done.py").exists()


def test_take_back_the_last_change_in_dev(builder):
    app, root, code = builder
    admin = Signed(app, "avery@example.test")
    ask(admin, "add a Priority field")
    assert admin.send("POST", "/api/builder/undo-dev").status_code == 200
    assert not (code / "chassis_app" / "priority.py").exists()
    assert admin.send("POST", "/api/builder/undo-dev").status_code == 409


def test_a_prompt_that_changes_nothing_saves_no_version(builder):
    app, root, code = builder
    admin = Signed(app, "avery@example.test")
    thread = ask(admin, "change nothing at all")
    assert thread["messages"][-1]["status"] == "done" and thread["messages"][-1]["files"] == []


def test_only_admins_can_use_the_builder(builder):
    app, root, code = builder
    editor = Signed(app, "eden@example.test")
    assert editor.get("/api/builder/thread").status_code == 403
    assert editor.send("POST", "/api/builder/prompt", {"text": "add a field"}).status_code == 403
    assert editor.send("POST", "/api/builder/promote").status_code == 403
    assert editor.send("POST", "/api/builder/back").status_code == 403


def test_without_an_agent_the_builder_says_so(builder, monkeypatch):
    app, root, code = builder
    monkeypatch.delenv("CHASSIS_BUILDER_COMMAND")
    admin = Signed(app, "avery@example.test")
    thread = ask(admin, "add a field")
    assert thread["agent_ready"] is False and "No coding agent" in thread["messages"][-1]["text"]
