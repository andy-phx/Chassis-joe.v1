from conftest import card


def put(who, card_id, **fields):
    return who.send("PUT", f"/api/docs/records/{card_id}", card(**fields))


def test_card_needs_only_a_kind_and_a_title(editor):
    reply = put(editor, "venture-cedar")
    assert reply.status_code == 200, reply.text
    data = reply.json()["data"]
    assert data["version"] == 1 and data["title"] == "Cedar Rentals"
    assert "owner" not in data and "next_step" not in data


def test_card_without_title_is_refused(editor):
    assert put(editor, "venture-x", title="  ").status_code == 400


def test_custom_fields_kinds_and_tags_are_kept(editor):
    reply = put(editor, "wo-1", type="work_order", title="Roof leak", tags=["urgent", "roofing"],
                fields={"priority": "high", "budget_cap": 1200}, anything_else="kept too")
    assert reply.status_code == 200, reply.text
    data = editor.get("/api/docs/records/wo-1").json()["data"]
    assert data["type"] == "work_order" and data["tags"] == ["urgent", "roofing"]
    assert data["fields"] == {"priority": "high", "budget_cap": 1200} and data["anything_else"] == "kept too"


def test_parent_must_exist(editor):
    assert put(editor, "task-1", type="task", title="Call vendor", parent="missing").status_code == 400
    put(editor, "venture-cedar")
    assert put(editor, "task-1", type="task", title="Call vendor", parent="venture-cedar").status_code == 200


def test_task_can_sit_under_a_task(editor):
    put(editor, "venture-cedar")
    put(editor, "task-1", type="task", title="Call vendor", parent="venture-cedar")
    assert put(editor, "task-2", type="task", title="Leave voicemail", parent="task-1").status_code == 200


def test_two_people_cannot_silently_overwrite_each_other(admin, editor):
    put(admin, "venture-cedar")
    first = admin.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"title": "Cedar Rentals LLC"}, "expected_version": 1})
    assert first.status_code == 200 and first.json()["version"] == 2
    second = editor.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"title": "Cedar Homes"}, "expected_version": 1})
    assert second.status_code == 409
    assert second.json()["error"]["current_version"] == 2
    assert admin.get("/api/docs/records/venture-cedar").json()["data"]["title"] == "Cedar Rentals LLC"


def test_canvas_style_version_claim_is_checked(admin, editor):
    """The canvas sends version = the version it saw + 1. A stale claim is a conflict."""
    put(admin, "venture-cedar")
    assert admin.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"status": "in_progress", "version": 2}}).status_code == 200
    assert editor.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"status": "done", "version": 2}}).status_code == 409


def test_history_records_who_changed_what(admin, editor):
    put(admin, "venture-cedar")
    editor.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"next_step": "Sign lease"}})
    entries = admin.get("/api/history", params={"collection": "records", "id": "venture-cedar"}).json()["entries"]
    assert [entry["op"] for entry in entries] == ["update", "create"]
    assert entries[0]["actor"]["name"] == "Eden Editor" and entries[1]["actor"]["name"] == "Avery Admin"
    assert entries[0]["before"].get("next_step") is None and entries[0]["after"]["next_step"] == "Sign lease"
    assert admin.get("/api/docs/records/venture-cedar").json()["data"]["updated_by"] == "Eden Editor"


def test_undo_puts_a_card_back(admin):
    put(admin, "venture-cedar")
    changed = admin.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"title": "Wrong name"}}).json()
    undone = admin.send("POST", "/api/undo", {"seq": changed["seq"]})
    assert undone.status_code == 200, undone.text
    assert undone.json()["data"]["title"] == "Cedar Rentals"
    assert admin.get("/api/history", params={"id": "venture-cedar"}).json()["entries"][0]["op"] == "undo"


def test_undo_refuses_when_a_newer_change_exists(admin):
    put(admin, "venture-cedar")
    first = admin.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"title": "One"}}).json()
    admin.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"title": "Two"}})
    assert admin.send("POST", "/api/undo", {"seq": first["seq"]}).status_code == 409


def test_undo_of_a_delete_brings_the_card_back(admin):
    put(admin, "venture-cedar")
    gone = admin.send("DELETE", "/api/docs/records/venture-cedar").json()
    assert admin.get("/api/docs/records/venture-cedar").status_code == 404
    assert admin.send("POST", "/api/undo", {"seq": gone["seq"]}).status_code == 200
    assert admin.get("/api/docs/records/venture-cedar").json()["data"]["title"] == "Cedar Rentals"


def test_delete_removes_from_board_but_history_keeps_it(admin):
    put(admin, "venture-cedar")
    assert admin.send("DELETE", "/api/docs/records/venture-cedar").status_code == 200
    assert admin.get("/api/docs/records").json()["docs"] == []
    entries = admin.get("/api/history", params={"id": "venture-cedar"}).json()["entries"]
    assert entries[0]["op"] == "delete" and entries[0]["before"]["title"] == "Cedar Rentals"


def test_archive_hides_a_card_and_everything_under_it_and_unarchive_restores(admin):
    put(admin, "venture-cedar")
    put(admin, "init-1", type="initiative", title="Launch", parent="venture-cedar")
    put(admin, "task-1", type="task", title="Call vendor", parent="init-1")
    put(admin, "venture-other", title="Other")
    archived = admin.send("POST", "/api/cards/venture-cedar/archive")
    assert archived.status_code == 200 and len(archived.json()["changed"]) == 3
    assert [doc["id"] for doc in admin.get("/api/docs/records").json()["docs"]] == ["venture-other"]
    assert len(admin.get("/api/docs/records", params={"include_archived": True}).json()["docs"]) == 4
    assert len(admin.send("POST", "/api/cards/venture-cedar/unarchive").json()["changed"]) == 3
    assert len(admin.get("/api/docs/records").json()["docs"]) == 4


def test_search_finds_cards_by_text_and_tag(admin):
    put(admin, "venture-cedar", tags=["rentals"])
    put(admin, "venture-other", title="Soft serve")
    assert [hit["id"] for hit in admin.get("/api/search", params={"q": "rentals"}).json()["hits"]] == ["venture-cedar"]


def test_sync_returns_only_what_changed(admin, editor):
    put(admin, "venture-cedar")
    first = editor.get("/api/sync").json()
    assert first["full"] and any(doc["id"] == "venture-cedar" for doc in first["changes"])
    assert editor.get("/api/sync", params={"since": first["seq"]}).json()["changes"] == []
    admin.send("PUT", "/api/docs/comments/c1", {"data": {"card_id": "venture-cedar", "author": "x", "text": "hello"}})
    admin.send("DELETE", "/api/docs/records/venture-cedar")
    later = editor.get("/api/sync", params={"since": first["seq"]}).json()
    assert {(doc["collection"], doc["id"], doc["deleted"]) for doc in later["changes"]} == {("comments", "c1", False), ("records", "venture-cedar", True)}


def test_other_collections_store_what_the_canvas_sends(editor):
    assert editor.send("PUT", "/api/docs/layout/main", {"data": {"positions": {"a": {"x": 1, "y": 2}}, "saved_at": "t1"}}).status_code == 200
    assert editor.send("PUT", "/api/docs/layout/main", {"data": {"positions": {}, "saved_at": "t2"}}).status_code == 200
    assert editor.get("/api/docs/layout/main").json()["data"]["saved_at"] == "t2"
    assert editor.send("PUT", "/api/docs/board_items/n1", {"data": {"kind": "note", "text": "hi", "x": 0, "y": 0, "version": 1}}).status_code == 200
    assert editor.send("PATCH", "/api/docs/board_items/n1", {"changes": {"text": "hey", "version": 2}}).status_code == 200
    assert editor.send("PUT", "/api/docs/nonsense/x", {"data": {}}).status_code == 404
