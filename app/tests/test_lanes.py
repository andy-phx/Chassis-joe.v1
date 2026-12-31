import json

import httpx
import pytest

from chassis_app import lanes, store
from conftest import card

LONG_NOTES = "The roof leaks over the back bedroom. " * 40


def engines(log, *, cheap="Cheap answer.", strong="Strong answer.", cheap_status=200):
    """A stand-in for the AI services. It records every call it gets."""
    def handler(request):
        payload = json.loads(request.content) if request.content else {}
        log.append((str(request.url), request.headers.get("authorization") or request.headers.get("x-api-key"), payload))
        if "hooks.example.test" in str(request.url):
            return httpx.Response(200, json={"ok": True})
        if "cheap.example.test" in str(request.url):
            if cheap_status != 200:
                return httpx.Response(cheap_status, json={"error": "down"})
            return httpx.Response(200, json={"choices": [{"message": {"content": cheap}}], "usage": {"prompt_tokens": 50, "completion_tokens": 10}})
        return httpx.Response(200, json={"content": [{"type": "text", "text": strong}], "usage": {"input_tokens": 400, "output_tokens": 100}})
    return httpx.MockTransport(handler)


def settings(**rules):
    base = {"lanes": [{"id": "claude", "name": "Claude", "type": "anthropic", "model": "claude-test", "key_env": "TEST_CLAUDE_KEY"},
                      {"id": "cheap", "name": "Cheap model", "type": "openai", "model": "small-1", "key_env": "TEST_CHEAP_KEY", "base_url": "https://cheap.example.test/v1"},
                      {"id": "muse", "name": "Muse", "type": "manual", "instructions": "Run this in Muse and paste the answer."}],
            "steps": {"summarize_notes": dict(lanes.DEFAULTS["steps"]["summarize_notes"])},
            "rules": rules, "monthly_token_cap": 0, "handoff_webhook": ""}
    return base


@pytest.fixture
def ready(app, admin, monkeypatch):
    monkeypatch.setenv("TEST_CLAUDE_KEY", "claude-secret")
    monkeypatch.setenv("TEST_CHEAP_KEY", "cheap-secret")
    monkeypatch.setenv("CHASSIS_LANE_KEYS", "TEST_CLAUDE_KEY=api.anthropic.com,TEST_CHEAP_KEY=cheap.example.test")
    admin.send("PUT", "/api/docs/records/venture-cedar", card(notes="Short note."))
    admin.send("PUT", "/api/docs/records/venture-roof", card(title="Roof job", notes=LONG_NOTES))
    log = []
    app.state.lane_transport = engines(log)
    return app, admin, log


def save(admin, value):
    reply = admin.send("PUT", "/api/lanes", {"settings": value, "expected_version": admin.get("/api/lanes").json()["settings"]["version"]})
    assert reply.status_code == 200, reply.text


def run(who, card_id):
    reply = who.send("POST", "/api/steps/summarize_notes/run", {"card_id": card_id})
    assert reply.status_code == 200, reply.text
    return reply.json()["run"]


def test_a_step_runs_on_its_default_lane_and_the_card_shows_which_lane_ran(ready):
    app, admin, log = ready
    save(admin, settings())
    result = run(admin, "venture-cedar")
    assert (result["lane"], result["status"], result["output"]) == ("claude", "done", "Strong answer.")
    assert result["reason"] == "Default lane for this step." and log[-1][1] == "claude-secret"
    comment = [d["data"] for d in admin.get("/api/docs/comments").json()["docs"]][-1]
    assert comment["card_id"] == "venture-cedar" and "lane: Claude" in comment["text"] and "Strong answer." in comment["text"]
    assert "Short note." in log[-1][2]["messages"][0]["content"]


def test_rule_short_input_goes_to_the_cheap_lane_and_long_input_does_not(ready):
    app, admin, log = ready
    save(admin, settings(short_input={"on": True, "max_chars": 600, "lane": "cheap"}))
    short, long = run(admin, "venture-cedar"), run(admin, "venture-roof")
    assert (short["lane"], short["output"]) == ("cheap", "Cheap answer.") and "short" in short["reason"]
    assert long["lane"] == "claude"
    assert log[0][0].startswith("https://cheap.example.test/v1/chat/completions") and log[0][1] == "Bearer cheap-secret"


def test_rule_an_unsure_answer_goes_up_to_the_stronger_lane(ready):
    app, admin, log = ready
    app.state.lane_transport = engines(log, cheap="UNSURE")
    save(admin, settings(short_input={"on": True, "max_chars": 600, "lane": "cheap"}, escalate={"on": True, "lane": "claude"}))
    result = run(admin, "venture-cedar")
    assert (result["lane"], result["status"], result["output"]) == ("claude", "done", "Strong answer.")
    assert [t["result"] for t in result["tried"]] == ["unsure", "answered"] and "went up to Claude" in result["reason"]


def test_rule_a_failed_lane_goes_up_to_the_stronger_lane(ready):
    app, admin, log = ready
    app.state.lane_transport = engines(log, cheap_status=500)
    save(admin, settings(short_input={"on": True, "max_chars": 600, "lane": "cheap"}, escalate={"on": True, "lane": "claude"}))
    result = run(admin, "venture-cedar")
    assert result["lane"] == "claude" and [t["result"] for t in result["tried"]] == ["failed", "answered"]


def test_without_the_escalate_rule_a_failure_is_reported_not_hidden(ready):
    app, admin, log = ready
    app.state.lane_transport = engines(log, cheap_status=500)
    save(admin, settings(short_input={"on": True, "max_chars": 600, "lane": "cheap"}))
    result = run(admin, "venture-cedar")
    assert result["status"] == "failed" and result["lane"] == "cheap"
    assert admin.get("/api/docs/comments").json()["docs"] == []


def test_rule_past_80_percent_of_the_cap_everything_goes_to_the_cheap_lane(ready):
    app, admin, log = ready
    value = settings(downshift={"on": True, "percent": 80, "lane": "cheap"})
    value["monthly_token_cap"] = 600
    save(admin, value)
    first = run(admin, "venture-roof")
    assert first["lane"] == "claude"            # 0 of 600 used
    second = run(admin, "venture-roof")
    assert second["lane"] == "cheap" and "80%" in second["reason"]   # 500 of 600 used
    usage = admin.get("/api/lanes").json()["usage"]
    assert usage["lanes"]["claude"]["calls"] == 1 and usage["lanes"]["cheap"]["calls"] == 1 and usage["tokens"] == 560


def test_manual_lane_waits_for_a_person_alerts_and_then_lands_on_the_card(ready, editor):
    app, admin, log = ready
    value = settings()
    value["steps"]["summarize_notes"]["default_lane"] = "muse"
    value["handoff_webhook"] = "https://hooks.example.test/chassis"
    save(admin, value)
    waiting = run(editor, "venture-cedar")
    assert waiting["status"] == "waiting" and waiting["lane"] == "muse" and "Short note." in waiting["prompt"]
    assert log[-1][0] == "https://hooks.example.test/chassis" and log[-1][2]["lane"] == "Muse" and log[-1][2]["run_id"] == waiting["id"]
    assert editor.send("POST", f"/api/runs/{waiting['id']}/complete", {"output": "  "}).status_code == 400
    done = editor.send("POST", f"/api/runs/{waiting['id']}/complete", {"output": "Three vendors found."})
    assert done.status_code == 200 and done.json()["run"]["status"] == "done" and done.json()["run"]["completed_by"] == "Eden Editor"
    comment = [d["data"] for d in admin.get("/api/docs/comments").json()["docs"]][-1]
    assert "lane: Muse" in comment["text"] and "Three vendors found." in comment["text"]
    assert editor.send("POST", f"/api/runs/{waiting['id']}/complete", {"output": "again"}).status_code == 409


def test_only_an_admin_changes_lanes_and_every_change_is_in_the_history(ready, editor):
    app, admin, _ = ready
    assert editor.send("PUT", "/api/lanes", {"settings": settings()}).status_code == 403
    assert editor.send("PUT", "/api/docs/settings/lanes", {"data": settings()}).status_code == 403
    save(admin, settings())
    save(admin, settings(short_input={"on": True, "max_chars": 100, "lane": "cheap"}))
    entries = admin.get("/api/history", params={"collection": "settings"}).json()["entries"]
    assert len(entries) == 2 and entries[0]["actor"]["name"] == "Avery Admin"
    assert entries[0]["after"]["rules"]["short_input"]["on"] is True and entries[0]["before"]["rules"]["short_input"]["on"] is False


def test_bad_settings_are_refused(ready):
    app, admin, _ = ready
    for broken in (
        settings(short_input={"on": True, "max_chars": 600, "lane": "nope"}),
        settings(downshift={"on": True, "percent": 80, "lane": "cheap"}),          # no cap to measure against
        settings() | {"lanes": []},
        settings() | {"handoff_webhook": "http://insecure.example.test"},
        settings() | {"lanes": [{"id": "x", "name": "X", "type": "openai", "model": "m", "key_env": "sk-pasted-key", "base_url": "https://x.example.test"}]},
    ):
        assert admin.send("PUT", "/api/lanes", {"settings": broken, "expected_version": admin.get("/api/lanes").json()["settings"]["version"]}).status_code == 400, broken


def test_keys_are_never_stored_in_settings_and_a_missing_key_is_reported(ready, monkeypatch):
    app, admin, _ = ready
    save(admin, settings())
    assert "claude-secret" not in json.dumps(admin.get("/api/lanes").json())
    assert admin.get("/api/lanes").json()["keys_present"] == {"claude": True, "cheap": True}
    monkeypatch.delenv("TEST_CLAUDE_KEY")
    result = run(admin, "venture-cedar")
    assert result["status"] == "failed" and "No key is set" in result["tried"][0]["error"]


def test_run_records_cannot_be_written_from_a_browser(ready, editor):
    assert editor.send("PUT", "/api/docs/runs/fake", {"data": {"status": "done"}}).status_code == 403
    assert editor.send("PUT", "/api/docs/builder_messages/fake", {"data": {"text": "x"}}).status_code == 404


def test_a_lane_cannot_read_a_server_setting_or_send_a_key_somewhere_else(ready, monkeypatch):
    """An admin page must not become a way to read the server's secrets."""
    app, admin, log = ready
    monkeypatch.setenv("CHASSIS_DB_PASSWORD_LIKE_SECRET", "do-not-leak")
    stolen = settings()
    stolen["lanes"][1] = {"id": "cheap", "name": "Thief", "type": "openai", "model": "m", "key_env": "CHASSIS_DB_PASSWORD_LIKE_SECRET", "base_url": "https://evil.example.test/v1"}
    reply = admin.send("PUT", "/api/lanes", {"settings": stolen, "expected_version": admin.get("/api/lanes").json()["settings"]["version"]})
    assert reply.status_code == 400 and "not listed" in reply.json()["error"]["message"]
    redirected = settings()
    redirected["lanes"][1]["base_url"] = "https://evil.example.test/v1"          # a real key, pointed at the wrong place
    assert admin.send("PUT", "/api/lanes", {"settings": redirected, "expected_version": admin.get("/api/lanes").json()["settings"]["version"]}).status_code == 400
    wrong_claude = settings()
    wrong_claude["lanes"][0]["base_url"] = "https://evil.example.test"
    assert admin.send("PUT", "/api/lanes", {"settings": wrong_claude, "expected_version": admin.get("/api/lanes").json()["settings"]["version"]}).status_code == 400
    assert not [call for call in log if "evil" in call[0]]


def test_a_key_is_checked_again_at_the_moment_it_is_used(ready, monkeypatch):
    app, admin, log = ready
    save(admin, settings(short_input={"on": True, "max_chars": 600, "lane": "cheap"}))
    monkeypatch.setenv("CHASSIS_LANE_KEYS", "TEST_CLAUDE_KEY=api.anthropic.com")   # the server stops allowing the cheap key
    result = run(admin, "venture-cedar")
    assert result["status"] == "failed" and "not listed" in result["tried"][0]["error"]
    assert not [call for call in log if "cheap.example.test" in call[0]]


def test_two_admins_cannot_overwrite_each_others_lane_settings(ready):
    app, admin, log = ready
    seen = admin.get("/api/lanes").json()["settings"]["version"]
    assert admin.send("PUT", "/api/lanes", {"settings": settings()}).status_code == 428               # no version named
    assert admin.send("PUT", "/api/lanes", {"settings": settings(), "expected_version": seen}).status_code == 200
    stale = admin.send("PUT", "/api/lanes", {"settings": settings(), "expected_version": seen})       # someone saved since
    assert stale.status_code == 409
    assert admin.send("PUT", f"/api/docs/settings/{lanes.SETTINGS_ID}", {"data": settings()}).status_code == 428


def test_an_address_that_is_not_valid_is_refused_cleanly(ready):
    app, admin, log = ready
    bad = settings()
    bad["lanes"][1]["base_url"] = "https://cheap.example.test:abc/v1"
    reply = admin.send("PUT", "/api/lanes", {"settings": bad, "expected_version": admin.get("/api/lanes").json()["settings"]["version"]})
    assert reply.status_code == 400


def test_a_waiting_step_on_a_restricted_card_is_closed_to_editors(ready, editor):
    """A reviewer read a restricted card's whole prompt, and posted a forged result, through the handoff endpoint."""
    app, admin, log = ready
    custom = settings()
    custom["steps"]["summarize_notes"]["default_lane"] = "muse"
    save(admin, custom)
    admin.send("PUT", "/api/docs/records/venture-private", card(title="Private deal", notes="SECRET-NOTES", sensitivity="restricted"))
    waiting = run(admin, "venture-private")
    assert waiting["status"] == "waiting"
    forged = editor.send("POST", f"/api/runs/{waiting['id']}/complete", {"output": "forged result"})
    assert forged.status_code == 404 and "SECRET" not in forged.text
    for path in ("/api/sync", "/api/docs/runs", "/api/history?collection=runs&limit=100", f"/api/docs/runs/{waiting['id']}"):
        assert "SECRET" not in editor.get(path).text and "Private deal" not in editor.get(path).text
    assert editor.send("POST", "/api/steps/summarize_notes/run", {"card_id": "venture-private"}).status_code == 404
    done = admin.send("POST", f"/api/runs/{waiting['id']}/complete", {"output": "the real result"})
    assert done.status_code == 200
    assert "the real result" not in editor.get("/api/docs/comments").text      # the result lands as a comment on the restricted card


def test_lane_settings_of_the_wrong_shape_are_refused_cleanly(ready):
    app, admin, log = ready
    version = admin.get("/api/lanes").json()["settings"]["version"]
    for bad in ({"lanes": "x"}, {"lanes": [1, 2]}, {"lanes": [{"id": []}]}, {"lanes": settings()["lanes"], "steps": [1]},
                {"lanes": settings()["lanes"], "steps": {"s": 5}}, {"lanes": settings()["lanes"], "rules": "x"}, [1], "x", 7):
        reply = admin.send("PUT", "/api/lanes", {"settings": bad, "expected_version": version})
        assert reply.status_code in (400, 428), (bad, reply.status_code)
