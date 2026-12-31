import json
import shutil
from pathlib import Path

import httpx
import pytest

from chassis_app import ai, db, ops, release, store
from conftest import card

APP_DIR = Path(__file__).resolve().parent.parent


def sample_export(path):
    export = {
        "records": [
            {"id": "venture-cedar", "data": {"id": "venture-cedar", "type": "venture", "title": "Cedar Rentals", "owner": "", "next_step": "", "version": 7}},
            {"id": "init-launch", "data": {"type": "initiative", "title": "Launch", "parent": "venture-cedar", "venture": "venture-cedar"}},
            {"id": "task-call", "data": {"type": "task", "title": "Call vendor", "parent": "init-launch", "status": "planned"}},
        ],
        "board_items": [{"id": "note-1", "data": {"kind": "note", "text": "Remember", "x": 10, "y": 20}}],
        "layout": [{"id": "main", "data": {"positions": {"venture-cedar": {"x": 0, "y": 0}}, "hidden": [], "saved_at": "2026-12-24T00:00:00Z"}}],
    }
    path.write_text(json.dumps(export))
    return path


def test_import_loads_every_item_and_counts_match(connection, tmp_path):
    written, problems = ops.import_export(connection, sample_export(tmp_path / "export.json"))
    assert written == {"board_items": 1, "layout": 1, "records": 3} and problems == []
    assert ops.counts(connection) == written
    assert store.get(connection, "records", "venture-cedar")["data"]["owner"] == ""
    assert store.history(connection, doc_id="venture-cedar")[0]["actor"]["name"] == "Import"


def test_import_refuses_a_store_that_already_has_items(connection, tmp_path):
    ops.import_export(connection, sample_export(tmp_path / "export.json"))
    with pytest.raises(ValueError):
        ops.import_export(connection, tmp_path / "export.json")


def test_import_names_cards_with_a_missing_parent(connection, tmp_path):
    (tmp_path / "bad.json").write_text(json.dumps({"records": [{"id": "t", "data": {"type": "task", "title": "Orphan", "parent": "gone"}}]}))
    with pytest.raises(ValueError, match="t: parent gone is missing"):
        ops.import_export(connection, tmp_path / "bad.json")
    assert ops.counts(connection) == {}                                   # nothing kept, so a corrected file can be imported
    _, problems = ops.import_export(connection, tmp_path / "bad.json", allow_missing_parents=True)
    assert problems == ["t: parent gone is missing"]


def test_backup_then_wipe_then_restore_brings_everything_back(connection, tmp_path):
    ops.import_export(connection, sample_export(tmp_path / "export.json"))
    before = ops.counts(connection)
    saved = ops.backup(connection, tmp_path / "backups")
    db_file = Path(connection.execute("PRAGMA database_list").fetchone()["file"])
    connection.close()
    for leftover in (db_file, Path(str(db_file) + "-wal"), Path(str(db_file) + "-shm")):
        leftover.unlink(missing_ok=True)
    assert not db_file.exists()
    assert ops.restore(saved, db_file) == before
    restored = db.connect(db_file)
    assert store.get(restored, "records", "task-call")["data"]["title"] == "Call vendor"
    assert len(store.history(restored, limit=500)) == 5


def test_cards_export_to_plain_text_files(connection, tmp_path):
    ops.import_export(connection, sample_export(tmp_path / "export.json"))
    assert ops.export_files(connection, tmp_path / "files") == 3
    text = (tmp_path / "files" / "venture-cedar.md").read_text()
    assert "# Cedar Rentals" in text and 'type: "venture"' in text


def make_root(tmp_path):
    root = tmp_path / "srv"
    shutil.copytree(APP_DIR / "chassis_app", root / "dev" / "code" / "chassis_app", ignore=shutil.ignore_patterns("__pycache__"))
    web = root / "dev" / "code" / "web" / "dist"
    (web / "static").mkdir(parents=True)
    (web / "login.html").write_text("<title>Sign in</title>")
    (web / "index.html").write_text("<title>Chassis</title>")
    return root


def test_promote_then_back_and_prod_data_is_untouched(tmp_path):
    root = make_root(tmp_path)
    first = release.promote(root)
    prod_db = root / "prod" / "data" / "chassis.db"
    connection = db.connect(prod_db)
    db.init(connection)
    store.put(connection, "records", "venture-cedar", card()["data"], store.SYSTEM)
    connection.close()

    marker = root / "dev" / "code" / "chassis_app" / "marker.py"
    marker.write_text("CHANGE = 'priority field'\n")
    second = release.promote(root)
    assert second["previous"] == first["release"] and second["cards"] == 1
    assert (root / "prod" / "current" / "chassis_app" / "marker.py").exists()
    assert Path(second["backup"]).exists()

    went = release.back(root)
    assert went["release"] == first["release"]
    assert not (root / "prod" / "current" / "chassis_app" / "marker.py").exists()
    after = db.connect(prod_db)
    assert store.get(after, "records", "venture-cedar")["data"]["title"] == "Cedar Rentals"
    assert not after.execute("SELECT 1 FROM accounts WHERE email LIKE 'release-check%'").fetchone()
    assert release.status(root)["current"] == first["release"] and len(release.status(root)["releases"]) == 2


def test_a_broken_change_is_refused_and_prod_keeps_running_the_old_version(tmp_path):
    root = make_root(tmp_path)
    good = release.promote(root)
    (root / "dev" / "code" / "chassis_app" / "api.py").write_text("raise RuntimeError('a bad prompt broke the app')\n")
    with pytest.raises(release.ReleaseError):
        release.promote(root)
    assert release.status(root) == {"current": good["release"], "releases": [good["release"]]}


def test_back_with_nothing_earlier_is_refused(tmp_path):
    root = make_root(tmp_path)
    release.promote(root)
    with pytest.raises(release.ReleaseError):
        release.back(root)


async def test_ai_answers_are_counted_and_capped(connection, monkeypatch):
    def handler(request):
        assert request.headers["x-api-key"] == "test-key"
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Start with Cedar."}], "usage": {"input_tokens": 40, "output_tokens": 6}})
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    assert await ai.sample(connection, "What needs me first?", transport=httpx.MockTransport(handler)) == "Start with Cedar."
    assert ai.usage(connection) | {"month": ""} == {"month": "", "calls": 1, "input_tokens": 40, "output_tokens": 6}
    monkeypatch.setenv("CHASSIS_AI_MONTHLY_CALLS", "1")
    with pytest.raises(ai.AiUnavailable):
        await ai.sample(connection, "Again?", transport=httpx.MockTransport(handler))


def test_ai_without_a_key_says_so(editor, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    reply = editor.send("POST", "/api/ai/sample", {"prompt": "hi"})
    assert reply.status_code == 503 and reply.json()["error"]["code"] == "ai_unavailable"


def test_restoring_from_a_file_that_is_not_there_changes_nothing(connection, tmp_path):
    """Before this was fixed, a wrong file name replaced the store with an empty one."""
    ops.import_export(connection, sample_export(tmp_path / "export.json"))
    db_file = Path(connection.execute("PRAGMA database_list").fetchone()["file"])
    with pytest.raises(RuntimeError, match="no backup file"):
        ops.restore(tmp_path / "backups" / "typo.db", db_file)
    assert not (tmp_path / "backups" / "typo.db").exists()
    (tmp_path / "notes.db").write_text("this is not a database")
    with pytest.raises(RuntimeError):
        ops.restore(tmp_path / "notes.db", db_file)
    import sqlite3
    with sqlite3.connect(tmp_path / "other.db") as other:
        other.execute("CREATE TABLE unrelated (x)")
    with pytest.raises(RuntimeError, match="not a Chassis backup"):
        ops.restore(tmp_path / "other.db", db_file)
    assert ops.counts(connection) == {"board_items": 1, "layout": 1, "records": 3}


def test_restore_keeps_the_store_it_replaced(connection, tmp_path):
    ops.import_export(connection, sample_export(tmp_path / "export.json"))
    saved = ops.backup(connection, tmp_path / "backups")
    store.put(connection, "records", "venture-later", {"type": "venture", "title": "Added after the backup"}, store.SYSTEM)
    db_file = Path(connection.execute("PRAGMA database_list").fetchone()["file"])
    connection.close()
    assert ops.restore(saved, db_file)["records"] == 3
    kept = db.connect(db_file.with_name(db_file.name + ".before-restore"))
    assert store.get(kept, "records", "venture-later")["data"]["title"] == "Added after the backup"


def test_import_works_after_the_first_admin_exists(app, connection, tmp_path):
    from conftest import add_person
    add_person(connection, "Avery Admin", "avery@example.test", "admin")      # the natural first step on a new server
    written, problems = ops.import_export(connection, sample_export(tmp_path / "export.json"))
    assert written["records"] == 3 and problems == []
    assert ops.counts(connection)["users"] == 1
    with pytest.raises(ValueError):                                           # but never on top of an existing board
        ops.import_export(connection, tmp_path / "export.json")


def test_the_dev_copy_of_the_data_carries_no_logins(tmp_path):
    from chassis_app import auth
    root = make_root(tmp_path)
    release.promote(root)
    prod = db.connect(root / "prod" / "data" / "chassis.db")
    db.init(prod)
    store.put(prod, "records", "venture-cedar", card()["data"], store.SYSTEM)
    account = auth.create_person(prod, name="Avery Admin", email="avery@example.test", role="admin", password="correct-horse-battery-1")
    auth.login(prod, "avery@example.test", "correct-horse-battery-1")
    store.put(prod, "users", "user-avery", {"name": "Avery Admin", "email": "avery@example.test"}, store.SYSTEM)
    prod.close()
    dev = db.connect(release.refresh_dev(root))
    assert store.get(dev, "records", "venture-cedar")["data"]["title"] == "Cedar Rentals"
    for table in ("accounts", "sessions", "login_tickets"):
        assert dev.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    dump = Path(release.refresh_dev(root)).read_bytes()
    assert b"avery@example.test" not in dump and b"scrypt$" not in dump


def test_a_version_being_checked_for_promote_sees_none_of_this_servers_keys(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a-real-key")
    monkeypatch.setenv("CHASSIS_DB", "/srv/chassis/prod/data/chassis.db")
    api = root / "dev" / "code" / "chassis_app" / "api.py"
    api.write_text("import os\nassert not [name for name in os.environ if name == 'ANTHROPIC_API_KEY' or name == 'CHASSIS_DB'], 'keys leaked into the check'\n" + api.read_text())
    assert release.promote(root)["release"]


def test_back_returns_to_the_version_prod_ran_before_never_one_already_left(tmp_path):
    """A reviewer promoted B, went back to A, promoted C, pressed Back, and landed on B."""
    root = make_root(tmp_path)
    a = release.promote(root)["release"]
    b = release.promote(root)["release"]
    assert release.back(root)["release"] == a
    c = release.promote(root)["release"]
    assert a < b < c
    assert release.back(root)["release"] == a
    with pytest.raises(release.ReleaseError):
        release.back(root)                      # nothing earlier than A on this path
    d = release.promote(root)["release"]
    assert release.back(root)["release"] == a and release.status(root)["current"] == a and d > c


def test_a_release_never_holds_a_link(tmp_path):
    import os
    root = make_root(tmp_path)
    (tmp_path / "outside.txt").write_text("prod secret")
    os.symlink(tmp_path / "outside.txt", root / "dev" / "code" / "web" / "dist" / "static" / "leak.txt")
    with pytest.raises(release.ReleaseError, match="link"):
        release.promote(root)
    assert release.status(root)["current"] is None


def test_an_import_with_a_bad_row_imports_nothing_and_can_be_tried_again(connection, tmp_path):
    export = json.loads(Path(sample_export(tmp_path / "export.json")).read_text())
    export["records"].append({"id": "venture-bad", "data": {"type": "venture", "title": ""}})
    (tmp_path / "bad.json").write_text(json.dumps(export))
    with pytest.raises(ValueError, match="venture-bad"):
        ops.import_export(connection, tmp_path / "bad.json")
    assert ops.counts(connection) == {}
    written, _ = ops.import_export(connection, tmp_path / "export.json")       # the retry is not refused
    assert written["records"] == 3


def test_a_mistyped_store_path_is_an_error_not_a_new_empty_store(tmp_path, monkeypatch, capsys):
    """A reviewer backed up a mistyped path and got a valid, empty backup that a later restore would accept."""
    from chassis_app import cli
    typo = tmp_path / "typo" / "none.db"
    monkeypatch.setenv("CHASSIS_DB", str(typo))
    for command in (["backup", str(tmp_path / "backups")], ["counts"], ["export-files", str(tmp_path / "files")], ["accounts"], ["serve"]):
        with pytest.raises(SystemExit) as stopped:
            cli.main(command)
        assert "no Chassis store" in str(stopped.value.code)
    assert not typo.exists() and not (tmp_path / "backups").exists()
    cli.main(["init"])
    assert typo.exists()


def test_an_empty_backup_never_replaces_a_store_that_has_cards(connection, tmp_path):
    ops.import_export(connection, sample_export(tmp_path / "export.json"))
    empty = db.connect(tmp_path / "empty.db"); db.init(empty)
    empty_backup = ops.backup(empty, tmp_path / "empty-backups")
    db_file = Path(connection.execute("PRAGMA database_list").fetchone()["file"])
    with pytest.raises(RuntimeError, match="is empty"):
        ops.restore(empty_backup, db_file)
    assert ops.counts(connection)["records"] == 3
    connection.close()
    assert ops.restore(empty_backup, db_file, allow_empty=True) == {}


def test_the_dev_copy_carries_no_restricted_content_and_no_step_runs(tmp_path):
    root = make_root(tmp_path)
    release.promote(root)
    prod = db.connect(root / "prod" / "data" / "chassis.db"); db.init(prod)
    store.put(prod, "records", "venture-cedar", card()["data"], store.SYSTEM)
    store.put(prod, "records", "init-private", {"type": "initiative", "title": "RESTR-TITLE", "notes": "RESTR-NOTES", "parent": "venture-cedar"}, store.SYSTEM)
    store.patch(prod, "records", "init-private", {"sensitivity": "Restricted"}, store.SYSTEM)
    store.put(prod, "records", "task-under", {"type": "task", "title": "Sits under it", "parent": "init-private"}, store.SYSTEM)
    store.put(prod, "comments", "c-1", {"card_id": "init-private", "text": "RESTR-COMMENT"}, store.SYSTEM)
    store.put(prod, "runs", "run-1", {"card_id": "venture-cedar", "prompt": "RUN-PROMPT", "status": "done"}, store.SYSTEM)
    prod.close()
    target = Path(release.refresh_dev(root))
    dump = target.read_bytes()
    for secret in (b"RESTR-TITLE", b"RESTR-NOTES", b"RESTR-COMMENT", b"RUN-PROMPT"):
        assert secret not in dump
    dev = db.connect(target)
    assert store.get(dev, "records", "task-under")["data"]["parent"] == "init-private"      # the board still hangs together
    assert store.get(dev, "records", "init-private")["data"]["title"].startswith("Restricted card")
    assert ops.verify_cards(dev) == []


def test_back_with_a_restart_that_fails_leaves_prod_where_it_was(tmp_path):
    """A reviewer saw Back move the link even though the restart failed; the next Back went two versions back."""
    root = make_root(tmp_path)
    a = release.promote(root)["release"]
    b = release.promote(root)["release"]
    c = release.promote(root)["release"]
    with pytest.raises(release.ReleaseError):
        release.back(root, restart_command="false")
    assert release.status(root)["current"] == c
    assert release.back(root)["release"] == b                 # one step, not two
    events = [json.loads(line)["event"] for line in (root / "prod" / "releases.log").read_text().splitlines()]
    assert "back_failed" in events and a < b < c


def test_only_a_real_store_counts_as_a_store(tmp_path, monkeypatch):
    from chassis_app import cli
    empty = tmp_path / "empty.db"
    empty.write_bytes(b"")
    other = tmp_path / "notes.db"
    other.write_text("not a database at all")
    for path in (empty, other):
        monkeypatch.setenv("CHASSIS_DB", str(path))
        with pytest.raises(SystemExit) as stopped:
            cli.main(["backup", str(tmp_path / "backups")])
        assert "no Chassis store" in str(stopped.value.code)
    assert not (tmp_path / "backups").exists()


def test_an_empty_backup_never_replaces_a_store_that_holds_only_notes(connection, tmp_path):
    store.put(connection, "board_items", "note-1", {"kind": "note", "text": "the only thing here"}, store.SYSTEM)
    empty = db.connect(tmp_path / "empty.db"); db.init(empty)
    empty_backup = ops.backup(empty, tmp_path / "empty-backups")
    db_file = Path(connection.execute("PRAGMA database_list").fetchone()["file"])
    with pytest.raises(RuntimeError, match="is empty"):
        ops.restore(empty_backup, db_file)
    assert ops.counts(connection) == {"board_items": 1}


def test_an_export_that_names_an_item_twice_is_refused(connection, tmp_path):
    twice = {"records": [{"id": "v", "data": {"type": "venture", "title": "One"}}, {"id": "v", "data": {"type": "venture", "title": "Two"}}]}
    (tmp_path / "twice.json").write_text(json.dumps(twice))
    with pytest.raises(ValueError, match="twice"):
        ops.import_export(connection, tmp_path / "twice.json")
    assert ops.counts(connection) == {}


def test_the_dev_copy_carries_nothing_linked_to_a_restricted_venture(tmp_path):
    root = make_root(tmp_path)
    release.promote(root)
    prod = db.connect(root / "prod" / "data" / "chassis.db"); db.init(prod)
    store.put(prod, "records", "venture-quiet", {"type": "venture", "title": "QUIET-TITLE", "sensitivity": "restricted"}, store.SYSTEM)
    store.put(prod, "records", "task-under", {"type": "task", "title": "UNDER-TITLE", "parent": "venture-quiet"}, store.SYSTEM)
    store.put(prod, "board_items", "note-1", {"kind": "note", "scope": "venture-quiet", "text": "STICKY-TEXT"}, store.SYSTEM)
    store.put(prod, "homer_messages", "hm-1", {"scope": "venture-quiet", "text": "HOMER-TEXT"}, store.SYSTEM)
    store.put(prod, "homer_summaries", "venture-quiet", {"scope": "venture-quiet", "text": "SUMMARY-TEXT"}, store.SYSTEM)
    store.put(prod, "board_items", "note-open", {"kind": "note", "scope": "board", "text": "OPEN-NOTE"}, store.SYSTEM)
    prod.close()
    dump = Path(release.refresh_dev(root)).read_bytes()
    for secret in (b"QUIET-TITLE", b"UNDER-TITLE", b"STICKY-TEXT", b"HOMER-TEXT", b"SUMMARY-TEXT"):
        assert secret not in dump
    assert b"OPEN-NOTE" in dump
    assert not list((root / "prod").glob("dev-copy-*"))            # the private working folder is gone
