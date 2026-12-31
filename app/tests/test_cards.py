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
    editor.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"next_step": "Sign lease"}, "expected_version": 1})
    entries = admin.get("/api/history", params={"collection": "records", "id": "venture-cedar"}).json()["entries"]
    assert [entry["op"] for entry in entries] == ["update", "create"]
    assert entries[0]["actor"]["name"] == "Eden Editor" and entries[1]["actor"]["name"] == "Avery Admin"
    assert entries[0]["before"].get("next_step") is None and entries[0]["after"]["next_step"] == "Sign lease"
    assert admin.get("/api/docs/records/venture-cedar").json()["data"]["updated_by"] == "Eden Editor"


def test_undo_puts_a_card_back(admin):
    put(admin, "venture-cedar")
    changed = admin.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"title": "Wrong name"}, "expected_version": 1}).json()
    undone = admin.send("POST", "/api/undo", {"seq": changed["seq"]})
    assert undone.status_code == 200, undone.text
    assert undone.json()["data"]["title"] == "Cedar Rentals"
    assert admin.get("/api/history", params={"id": "venture-cedar"}).json()["entries"][0]["op"] == "undo"


def test_undo_refuses_when_a_newer_change_exists(admin):
    put(admin, "venture-cedar")
    first = admin.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"title": "One"}, "expected_version": 1}).json()
    admin.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"title": "Two"}, "expected_version": 2})
    assert admin.send("POST", "/api/undo", {"seq": first["seq"]}).status_code == 409


def test_undo_of_a_delete_brings_the_card_back(admin):
    put(admin, "venture-cedar")
    gone = admin.send("DELETE", "/api/docs/records/venture-cedar?expected_version=1").json()
    assert admin.get("/api/docs/records/venture-cedar").status_code == 404
    assert admin.send("POST", "/api/undo", {"seq": gone["seq"]}).status_code == 200
    assert admin.get("/api/docs/records/venture-cedar").json()["data"]["title"] == "Cedar Rentals"


def test_delete_removes_from_board_but_history_keeps_it(admin):
    put(admin, "venture-cedar")
    assert admin.send("DELETE", "/api/docs/records/venture-cedar?expected_version=1").status_code == 200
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
    admin.send("DELETE", "/api/docs/records/venture-cedar?expected_version=1")
    later = editor.get("/api/sync", params={"since": first["seq"]}).json()
    assert {(doc["collection"], doc["id"], doc["deleted"]) for doc in later["changes"]} == {("comments", "c1", False), ("records", "venture-cedar", True)}


def test_other_collections_store_what_the_canvas_sends(editor):
    assert editor.send("PUT", "/api/docs/layout/main", {"data": {"positions": {"a": {"x": 1, "y": 2}}, "saved_at": "t1"}}).status_code == 200
    assert editor.send("PUT", "/api/docs/layout/main", {"data": {"positions": {}, "saved_at": "t2"}}).status_code == 200
    assert editor.get("/api/docs/layout/main").json()["data"]["saved_at"] == "t2"
    assert editor.send("PUT", "/api/docs/board_items/n1", {"data": {"kind": "note", "text": "hi", "x": 0, "y": 0, "version": 1}}).status_code == 200
    assert editor.send("PATCH", "/api/docs/board_items/n1", {"changes": {"text": "hey", "version": 2}}).status_code == 200
    assert editor.send("PUT", "/api/docs/nonsense/x", {"data": {}}).status_code == 404


def test_a_card_cannot_be_changed_or_deleted_without_saying_which_version_it_started_from(admin, editor):
    """Without this, a save with no version would quietly overwrite someone else's newer one."""
    put(admin, "venture-cedar")
    assert editor.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"title": "Blind edit"}}).status_code == 428
    assert editor.send("PUT", "/api/docs/records/venture-cedar", {"data": {"type": "venture", "title": "Blind replace"}}).status_code == 428
    assert editor.send("DELETE", "/api/docs/records/venture-cedar").status_code == 428
    assert editor.send("DELETE", "/api/docs/records/venture-cedar?expected_version=7").status_code == 409
    assert admin.get("/api/docs/records/venture-cedar").json()["data"]["title"] == "Cedar Rentals"
    assert editor.send("DELETE", "/api/docs/records/venture-cedar?expected_version=1").status_code == 200


def test_restricted_cards_reach_admins_only(app, admin, editor):
    from fastapi.testclient import TestClient
    put(admin, "venture-cedar")
    put(admin, "venture-private", title="Private deal", sensitivity="restricted")
    assert sorted(d["id"] for d in admin.get("/api/docs/records").json()["docs"]) == ["venture-cedar", "venture-private"]
    assert [d["id"] for d in editor.get("/api/docs/records").json()["docs"]] == ["venture-cedar"]
    assert editor.get("/api/docs/records/venture-private").status_code == 404
    assert "Private deal" not in editor.get("/api/sync").text and "Private deal" not in editor.get("/api/history").text
    assert editor.get("/api/search", params={"q": "private"}).json()["hits"] == []
    assert editor.send("PATCH", "/api/docs/records/venture-private", {"changes": {"title": "x"}, "expected_version": 1}).status_code == 404
    assert editor.send("POST", "/api/cards/venture-private/archive").status_code == 404
    key = admin.send("POST", "/api/admin/agents", {"name": "Hermes"}).json()["key"]
    hermes = TestClient(app, headers={"Authorization": f"Bearer {key}"})
    assert [c["id"] for c in hermes.get("/api/agent/cards").json()["cards"]] == ["venture-cedar"]
    assert hermes.get("/api/agent/cards/venture-private").status_code == 404
    assert hermes.post("/api/agent/notes", json={"card_id": "venture-private", "text": "x"}).status_code == 404
    # a card that becomes restricted disappears from an editor's screen on the next sync
    seq = editor.get("/api/sync").json()["seq"]
    admin.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"sensitivity": "restricted"}, "expected_version": 1})
    change = editor.get("/api/sync", params={"since": seq}).json()["changes"]
    assert [(c["id"], c["deleted"], c["data"]) for c in change] == [("venture-cedar", True, None)]


def test_undo_follows_the_same_rules_as_any_other_change(app, admin, editor):
    from chassis_app import lanes
    saved = admin.send("PUT", "/api/lanes", {"settings": lanes.DEFAULTS, "expected_version": 0})
    assert saved.status_code == 200, saved.text
    seq = admin.get("/api/history", params={"collection": "settings"}).json()["entries"][0]["seq"]
    assert editor.send("POST", "/api/undo", {"seq": seq}).status_code == 403          # an admin-only setting
    renamed = admin.send("PATCH", f"/api/docs/users/{admin.account['person_id']}", {"changes": {"name": "Avery A."}}).json()
    assert editor.send("POST", "/api/undo", {"seq": renamed["seq"]}).status_code == 403   # someone else's People entry
    admin.send("PUT", "/api/docs/comments/c-admin", {"data": {"card_id": "x", "text": "Admin's note"}})
    comment_seq = admin.get("/api/history", params={"collection": "comments"}).json()["entries"][0]["seq"]
    assert editor.send("POST", "/api/undo", {"seq": comment_seq}).status_code == 403    # someone else's comment
    assert admin.send("POST", "/api/undo", {"seq": seq}).status_code == 200
    put(editor, "venture-cedar")
    mine = editor.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"title": "Oops"}, "expected_version": 1}).json()
    assert editor.send("POST", "/api/undo", {"seq": mine["seq"]}).status_code == 200      # an ordinary card change is fine


def test_only_the_author_or_an_admin_changes_a_comment(app, admin, editor):
    from fastapi.testclient import TestClient
    put(admin, "venture-cedar")
    admin.send("PUT", "/api/docs/comments/c-admin", {"data": {"card_id": "venture-cedar", "text": "Admin's note"}})
    key = admin.send("POST", "/api/admin/agents", {"name": "Hermes"}).json()["key"]
    note = TestClient(app, headers={"Authorization": f"Bearer {key}"}).post("/api/agent/notes", json={"card_id": "venture-cedar", "text": "Hermes's note"}).json()["note"]
    for comment_id in ("c-admin", note["id"]):
        assert editor.send("PATCH", f"/api/docs/comments/{comment_id}", {"changes": {"text": "Rewritten"}}).status_code == 403
        assert editor.send("PUT", f"/api/docs/comments/{comment_id}", {"data": {"card_id": "venture-cedar", "text": "Rewritten"}}).status_code == 403
        assert editor.send("DELETE", f"/api/docs/comments/{comment_id}").status_code == 403
    assert admin.get(f"/api/docs/comments/{note['id']}").json()["data"]["text"] == "Hermes's note"
    editor.send("PUT", "/api/docs/comments/c-mine", {"data": {"card_id": "venture-cedar", "text": "Mine"}})
    assert editor.send("PATCH", "/api/docs/comments/c-mine", {"changes": {"text": "Mine, edited"}}).status_code == 200
    assert editor.send("DELETE", "/api/docs/comments/c-mine").status_code == 200
    assert admin.send("DELETE", f"/api/docs/comments/{note['id']}").status_code == 200   # an admin can tidy up


def test_a_value_that_would_break_everyones_sync_is_refused(admin, editor):
    """A reviewer saved a not-a-number value and a broken character; after that every sync failed for everyone."""
    put(admin, "venture-cedar")
    raw = '{"data": {"type": "venture", "title": "Bad number", "fields": {"a": NaN}}}'
    headers = {"X-Chassis-CSRF": editor.csrf, "Content-Type": "application/json"}
    assert editor.client.put("/api/docs/records/venture-nan", content=raw, headers=headers).status_code == 400
    assert editor.client.put("/api/docs/records/venture-inf", content=raw.replace("NaN", "Infinity"), headers=headers).status_code == 400
    half = '{"data": {"type": "venture", "title": "Half a character \\ud800"}}'
    assert editor.client.put("/api/docs/records/venture-half", content=half, headers=headers).status_code == 400
    assert editor.client.put("/api/docs/comments/c-half", content='{"data": {"card_id": "venture-cedar", "text": "\\udfff"}}', headers=headers).status_code == 400
    for who in (admin, editor):
        assert who.get("/api/sync").status_code == 200 and who.get("/api/history").status_code == 200
    assert [d["id"] for d in admin.get("/api/docs/records").json()["docs"]] == ["venture-cedar"]


def restricted_setup(app, admin):
    put(admin, "venture-cedar")
    put(admin, "init-open", type="initiative", title="Open initiative", parent="venture-cedar")
    put(admin, "init-private", type="initiative", title="Private deal", parent="init-open", notes="SECRET-NOTES")
    admin.send("PUT", "/api/docs/comments/c-private", {"data": {"card_id": "init-private", "text": "SECRET-COMMENT"}})
    admin.send("PATCH", "/api/docs/records/init-private", {"changes": {"sensitivity": "restricted"}, "expected_version": 1})


def everything_an_editor_can_read(editor):
    return " ".join(editor.get(path).text for path in (
        "/api/sync", "/api/docs/records", "/api/docs/records?include_archived=true", "/api/docs/comments", "/api/docs/runs",
        "/api/history?limit=500", "/api/history?collection=records&limit=500", "/api/history?id=init-private&limit=500",
        "/api/history?collection=comments&limit=500", "/api/history?collection=runs&limit=500", "/api/search?q=private", "/api/search?q=secret"))


def test_nothing_about_a_restricted_card_reaches_an_editor(app, admin, editor):
    """A reviewer found four leaks: archiving the parent, step runs, comments, and the card's history from before it was restricted."""
    restricted_setup(app, admin)
    read = everything_an_editor_can_read(editor)
    assert "SECRET" not in read and "Private deal" not in read and "init-private" not in read
    # archiving a card above it neither shows it nor touches it
    refused = editor.send("POST", "/api/cards/init-open/archive")
    assert refused.status_code == 403 and "SECRET" not in refused.text and "Private deal" not in refused.text
    assert editor.send("POST", "/api/cards/venture-cedar/archive").status_code == 403
    assert admin.get("/api/docs/records/init-private").json()["archived"] is False
    # the comment cannot be read, changed, deleted, or added to
    assert editor.get("/api/docs/comments/c-private").status_code == 404
    assert editor.send("PATCH", "/api/docs/comments/c-private", {"changes": {"text": "x"}}).status_code == 404
    assert editor.send("PUT", "/api/docs/comments/c-new", {"data": {"card_id": "init-private", "text": "hello"}}).status_code == 404
    # an admin still sees all of it
    assert "SECRET-NOTES" in admin.get("/api/sync").text and "SECRET-COMMENT" in admin.get("/api/docs/comments").text
    # deleting the card does not open its past up
    admin.send("DELETE", "/api/docs/records/init-private?expected_version=2")
    read = everything_an_editor_can_read(editor)
    assert "SECRET" not in read and "Private deal" not in read


def test_a_comment_disappears_from_an_open_screen_when_its_card_becomes_restricted(app, admin, editor):
    put(admin, "venture-cedar", notes="will be private")
    admin.send("PUT", "/api/docs/comments/c-1", {"data": {"card_id": "venture-cedar", "text": "said before"}})
    seq = editor.get("/api/sync").json()["seq"]
    admin.send("PATCH", "/api/docs/records/venture-cedar", {"changes": {"sensitivity": "restricted"}, "expected_version": 1})
    admin.send("PATCH", "/api/docs/comments/c-1", {"changes": {"text": "said after"}})
    changes = editor.get("/api/sync", params={"since": seq}).json()["changes"]
    assert sorted((c["id"], c["deleted"], c["data"]) for c in changes) == [("c-1", True, None), ("venture-cedar", True, None)]


def test_restricted_is_restricted_however_it_is_typed(app, admin, editor):
    from fastapi.testclient import TestClient
    for n, spelling in enumerate(("Restricted", "RESTRICTED", " restricted ")):
        put(admin, f"venture-{n}", title=f"Hidden {n}", sensitivity=spelling)
        assert editor.get(f"/api/docs/records/venture-{n}").status_code == 404
    key = admin.send("POST", "/api/admin/agents", {"name": "Hermes"}).json()["key"]
    assert TestClient(app, headers={"Authorization": f"Bearer {key}"}).get("/api/agent/cards").json()["cards"] == []
    assert editor.get("/api/docs/records").json()["docs"] == []


def test_an_editor_cannot_bring_back_someone_elses_deleted_comment(app, admin, editor):
    put(admin, "venture-cedar")
    admin.send("PUT", "/api/docs/comments/c-admin", {"data": {"card_id": "venture-cedar", "text": "Admin's note"}})
    gone = admin.send("DELETE", "/api/docs/comments/c-admin").json()
    assert editor.send("POST", "/api/undo", {"seq": gone["seq"]}).status_code == 403
    assert admin.get("/api/docs/comments/c-admin").status_code == 404
    editor.send("PUT", "/api/docs/comments/c-mine", {"data": {"card_id": "venture-cedar", "text": "Mine"}})
    mine_gone = editor.send("DELETE", "/api/docs/comments/c-mine").json()
    assert editor.send("POST", "/api/undo", {"seq": mine_gone["seq"]}).status_code == 200       # your own, yes
    assert admin.send("POST", "/api/undo", {"seq": gone["seq"]}).status_code == 200            # an admin, yes


def test_a_removed_restricted_card_cannot_be_reopened_by_reusing_its_id(app, admin, editor):
    """A reviewer made a new card with a removed restricted card's id and read its old comments and notes."""
    restricted_setup(app, admin)
    admin.send("DELETE", "/api/docs/records/init-private?expected_version=2")
    again = editor.send("PUT", "/api/docs/records/init-private", {"data": {"type": "initiative", "title": "Mine now", "parent": "venture-cedar"}})
    assert again.status_code == 404
    read = everything_an_editor_can_read(editor)
    assert "SECRET" not in read and "init-private" not in read          # sync does not hand out the id either
    assert editor.send("PUT", "/api/docs/comments/c-new", {"data": {"card_id": "init-private", "text": "hello"}}).status_code == 404
    assert admin.send("PUT", "/api/docs/records/init-private", {"data": {"type": "initiative", "title": "Back, by an admin", "sensitivity": "restricted"}}).status_code == 200


def test_search_results_say_nothing_about_cards_you_cannot_see(app, admin, editor):
    """A reviewer read a restricted card's text letter by letter from how many results came back."""
    for n in range(30):
        put(editor, f"task-{n:02d}", type="task", title=f"Task {n:02d} alpha")
    without = [hit["id"] for hit in editor.get("/api/search", params={"q": "alpha"}).json()["hits"]]
    put(admin, "aaa-private", title="alpha secret", sensitivity="restricted")       # sorts first, matches the search
    with_it = [hit["id"] for hit in editor.get("/api/search", params={"q": "alpha"}).json()["hits"]]
    assert with_it == without and len(with_it) == 25
    assert editor.get("/api/search", params={"q": "alpha secret"}).json()["hits"] == []
    from fastapi.testclient import TestClient
    key = admin.send("POST", "/api/admin/agents", {"name": "Hermes"}).json()["key"]
    agent_hits = [card["id"] for card in TestClient(app, headers={"Authorization": f"Bearer {key}"}).get("/api/agent/search", params={"q": "alpha"}).json()["cards"]]
    assert agent_hits == without


def test_everything_under_or_linked_to_a_restricted_card_is_closed_too(app, admin, editor):
    """A reviewer read Homer chats and sticky notes on a restricted venture, and the cards under a restricted card."""
    from fastapi.testclient import TestClient
    put(admin, "venture-quiet", title="Quiet venture", notes="VENTURE-SECRET")
    put(admin, "init-under", type="initiative", title="UNDER-SECRET", parent="venture-quiet", venture="venture-quiet")
    put(admin, "task-deep", type="task", title="DEEP-SECRET", parent="init-under", venture="venture-quiet")
    admin.send("PUT", "/api/docs/board_items/note-1", {"data": {"kind": "note", "scope": "venture-quiet", "text": "STICKY-SECRET"}})
    admin.send("PUT", "/api/docs/homer_messages/hm-1", {"data": {"scope": "venture-quiet", "role": "user", "text": "HOMER-SECRET"}})
    admin.send("PUT", "/api/docs/homer_summaries/venture-quiet", {"data": {"scope": "venture-quiet", "text": "SUMMARY-SECRET"}})
    admin.send("PATCH", "/api/docs/records/venture-quiet", {"changes": {"sensitivity": "Restricted."}, "expected_version": 1})
    admin.send("PATCH", "/api/docs/homer_messages/hm-1", {"changes": {"text": "HOMER-SECRET edited after"}})
    read = " ".join(editor.get(path).text for path in ("/api/sync", "/api/docs/records", "/api/docs/board_items", "/api/docs/homer_messages",
                                                         "/api/docs/homer_summaries", "/api/history?limit=500", "/api/search?q=secret"))
    assert "SECRET" not in read
    for path in ("/api/docs/records/init-under", "/api/docs/records/task-deep", "/api/docs/board_items/note-1", "/api/docs/homer_summaries/venture-quiet"):
        assert editor.get(path).status_code == 404
    assert editor.send("PATCH", "/api/docs/board_items/note-1", {"changes": {"text": "x"}}).status_code == 404
    assert editor.send("PUT", "/api/docs/board_items/note-2", {"data": {"kind": "note", "scope": "venture-quiet", "text": "x"}}).status_code == 404
    assert editor.send("PUT", "/api/docs/records/task-new", {"data": {"type": "task", "title": "x", "parent": "init-under"}}).status_code in (400, 404)
    key = admin.send("POST", "/api/admin/agents", {"name": "Hermes"}).json()["key"]
    hermes = TestClient(app, headers={"Authorization": f"Bearer {key}"})
    assert "SECRET" not in hermes.get("/api/agent/cards").text and hermes.get("/api/agent/cards/task-deep").status_code == 404
    assert "STICKY-SECRET" in admin.get("/api/docs/board_items").text and "DEEP-SECRET" in admin.get("/api/sync").text


def test_deeply_nested_data_is_refused_before_it_can_break_sync(admin, editor):
    """A reviewer nested a sticky note 1,000 levels deep; sync and history then failed for everyone."""
    deep = "x"
    for _ in range(40):
        deep = {"a": deep}
    assert editor.send("PUT", "/api/docs/board_items/note-deep", {"data": {"kind": "note", "text": "t", "extra": deep}}).status_code == 400
    raw = '{"data": {"kind": "note", "extra": ' + "[" * 1200 + "]" * 1200 + "}}"
    reply = editor.client.put("/api/docs/board_items/note-deeper", content=raw, headers={"X-Chassis-CSRF": editor.csrf, "Content-Type": "application/json"})
    assert reply.status_code == 400
    shallow = {"a": {"b": {"c": [1, 2, {"d": "fine"}]}}}
    assert editor.send("PUT", "/api/docs/board_items/note-ok", {"data": {"kind": "note", "text": "t", "extra": shallow}}).status_code == 200
    for who in (admin, editor):
        assert who.get("/api/sync").status_code == 200 and who.get("/api/history").status_code == 200
