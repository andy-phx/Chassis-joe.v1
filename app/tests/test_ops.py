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
    _, problems = ops.import_export(connection, tmp_path / "bad.json")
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
