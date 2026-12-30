from fastapi.testclient import TestClient

from conftest import card


def hermes(app, admin):
    made = admin.send("POST", "/api/admin/agents", {"name": "Hermes"})
    assert made.status_code == 200, made.text
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {made.json()['key']}"
    return client, made.json()


def test_agent_reads_cards_and_adds_a_note_under_its_own_name(app, admin):
    admin.send("PUT", "/api/docs/records/venture-cedar", card())
    client, _ = hermes(app, admin)
    assert [c["id"] for c in client.get("/api/agent/cards").json()["cards"]] == ["venture-cedar"]
    note = client.post("/api/agent/notes", json={"card_id": "venture-cedar", "text": "Lease renewal is due in March."})
    assert note.status_code == 200, note.text
    seen = client.get("/api/agent/cards/venture-cedar").json()
    assert seen["notes"][0]["text"] == "Lease renewal is due in March."
    entry = admin.get("/api/history", params={"collection": "comments"}).json()["entries"][0]
    assert entry["actor"] == {"id": seen["notes"][0]["author"], "name": "Hermes", "kind": "agent"}
    people = {doc["id"]: doc["data"] for doc in admin.get("/api/docs/users").json()["docs"]}
    assert people[seen["notes"][0]["author"]]["name"] == "Hermes"


def test_agent_cannot_edit_delete_or_reach_anything_else(app, admin):
    admin.send("PUT", "/api/docs/records/venture-cedar", card())
    client, _ = hermes(app, admin)
    assert client.put("/api/docs/records/venture-cedar", json=card(title="Hijacked")).status_code == 403
    assert client.patch("/api/docs/records/venture-cedar", json={"changes": {"title": "Hijacked"}}).status_code == 403
    assert client.delete("/api/docs/records/venture-cedar").status_code == 403
    assert client.get("/api/docs/records").status_code == 403
    assert client.get("/api/sync").status_code == 403
    assert client.get("/api/admin/accounts").status_code == 403
    assert client.post("/api/ai/sample", json={"prompt": "hi"}).status_code == 403
    assert admin.get("/api/docs/records/venture-cedar").json()["data"]["title"] == "Cedar Rentals"


def test_agent_note_on_a_missing_card_is_refused(app, admin):
    client, _ = hermes(app, admin)
    assert client.post("/api/agent/notes", json={"card_id": "nope", "text": "x"}).status_code == 404


def test_a_bad_or_rotated_key_is_refused(app, admin):
    client, made = hermes(app, admin)
    assert TestClient(app).get("/api/agent/cards", headers={"Authorization": "Bearer chs_wrong"}).status_code == 401
    assert admin.send("POST", f"/api/admin/agents/{made['id']}/rotate").status_code == 200
    assert client.get("/api/agent/cards").status_code == 401
