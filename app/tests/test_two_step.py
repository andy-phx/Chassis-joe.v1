import time

from fastapi.testclient import TestClient

from chassis_app import auth
from conftest import PASSWORD, Signed, card, next_code


def turn_on(who):
    start = who.send("POST", "/api/me/two-step/start", {"password": PASSWORD}).json()
    assert start["link"].startswith("otpauth://totp/Chassis:") and "<svg" in start["qr_svg"]
    confirmed = who.send("POST", "/api/me/two-step/confirm", {"code": auth.totp_code(start["secret"])})
    assert confirmed.status_code == 200, confirmed.text
    return start["secret"], confirmed.json()["recovery_codes"]


def test_two_step_login_needs_the_password_and_then_the_code(app, editor):
    secret, _ = turn_on(editor)
    client = TestClient(app)
    first = client.post("/api/login", json={"email": "eden@example.test", "password": PASSWORD})
    assert first.status_code == 200 and first.json()["two_step"] is True and "account" not in first.json()
    assert client.get("/api/sync").status_code == 401  # the password alone opens nothing
    assert client.post("/api/login/verify", json={"ticket": first.json()["ticket"], "code": "000000"}).status_code == 401
    done = client.post("/api/login/verify", json={"ticket": first.json()["ticket"], "code": next_code(secret)})
    assert done.status_code == 200 and done.json()["account"]["two_step"] is True
    assert client.get("/api/sync").status_code == 200


def test_a_wrong_setup_code_does_not_switch_it_on(editor):
    editor.send("POST", "/api/me/two-step/start", {"password": PASSWORD})
    assert editor.send("POST", "/api/me/two-step/confirm", {"code": "123456"}).status_code == 400
    assert editor.get("/api/session").json()["account"]["two_step"] is False


def test_too_many_wrong_codes_ends_the_attempt(app, editor):
    secret, _ = turn_on(editor)
    client = TestClient(app)
    ticket = client.post("/api/login", json={"email": "eden@example.test", "password": PASSWORD}).json()["ticket"]
    for _ in range(auth.TICKET_TRIES):
        assert client.post("/api/login/verify", json={"ticket": ticket, "code": "111111"}).status_code == 401
    assert client.post("/api/login/verify", json={"ticket": ticket, "code": next_code(secret)}).status_code == 401


def test_a_recovery_code_works_once(app, editor):
    _, recovery = turn_on(editor)
    for expected in (200, 401):
        client = TestClient(app)
        ticket = client.post("/api/login", json={"email": "eden@example.test", "password": PASSWORD}).json()["ticket"]
        assert client.post("/api/login/verify", json={"ticket": ticket, "code": recovery[0]}).status_code == expected


def signed_in_again(app, secret, password=PASSWORD):
    """Switching two-step on signs everyone out. This signs the editor back in, with a code."""
    return Signed(app, "eden@example.test", password, two_step=secret)


def test_secrets_for_two_step_are_not_shown_again_and_recovery_codes_are_hashed(app, connection, editor):
    secret, recovery = turn_on(editor)
    again = signed_in_again(app, secret)
    assert again.send("POST", "/api/me/two-step/start", {"password": PASSWORD}).status_code == 409
    stored = connection.execute("SELECT recovery_hashes FROM accounts WHERE email = 'eden@example.test'").fetchone()[0]
    assert all(code not in stored and code.replace("-", "") not in stored for code in recovery)
    assert all(len(code.replace("-", "")) == 20 for code in recovery)          # 80 random bits each


def test_switching_two_step_on_signs_out_every_session_that_used_only_a_password(app, editor):
    other_browser = Signed(app, "eden@example.test")
    turn_on(editor)
    assert editor.get("/api/sync").status_code == 401 and other_browser.get("/api/sync").status_code == 401


def test_admin_can_reset_someones_two_step(app, admin, editor):
    turn_on(editor)
    assert admin.send("POST", f"/api/admin/accounts/{editor.account['id']}/two-step-reset").status_code == 200
    assert "account" in TestClient(app).post("/api/login", json={"email": "eden@example.test", "password": PASSWORD}).json()


def test_switching_it_off_needs_the_password(app, editor):
    secret, _ = turn_on(editor)
    again = signed_in_again(app, secret)
    assert again.send("POST", "/api/me/two-step/off", {"password": "wrong-password-000"}).status_code == 400
    assert again.send("POST", "/api/me/two-step/off", {"password": PASSWORD}).status_code == 200


def test_when_two_step_is_required_nothing_opens_until_it_is_set_up(app, editor, monkeypatch):
    monkeypatch.setenv("CHASSIS_REQUIRE_TWO_STEP", "1")
    blocked = editor.get("/api/sync")
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "two_step_required"
    assert editor.send("PUT", "/api/docs/records/venture-cedar", card()).status_code == 403
    assert editor.get("/api/session").json()["must_set_up_two_step"] is True
    secret, _ = turn_on(editor)
    again = signed_in_again(app, secret)
    assert again.get("/api/sync").status_code == 200
    assert again.send("POST", "/api/me/two-step/off", {"password": PASSWORD}).status_code == 400


def test_a_person_changes_their_own_password(app, editor):
    assert editor.send("POST", "/api/me/password", {"current": "not-my-password-1", "new": "another-long-password-9"}).status_code == 400
    assert editor.send("POST", "/api/me/password", {"current": PASSWORD, "new": "short"}).status_code == 400
    assert editor.send("POST", "/api/me/password", {"current": PASSWORD, "new": "another-long-password-9"}).status_code == 200
    assert editor.get("/api/sync").status_code == 401   # changing it signs you out everywhere, this browser included
    assert Signed(app, "eden@example.test", "another-long-password-9").get("/api/sync").status_code == 200


def test_codes_follow_the_published_standard():
    assert auth.totp_code("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", at=59) == "287082"
    assert auth.totp_code("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", at=1111111109) == "081804"
    assert auth._totp_ok("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", auth.totp_code("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", at=time.time() - 30))


def test_setting_up_two_step_needs_the_password_not_just_an_open_session(editor):
    assert editor.send("POST", "/api/me/two-step/start", {}).status_code == 400
    assert editor.send("POST", "/api/me/two-step/start", {"password": "not-the-password-1"}).status_code == 400
    assert editor.get("/api/session").json()["account"]["two_step"] is False


def test_a_code_is_accepted_only_once(app, editor):
    secret, _ = turn_on(editor)
    code = next_code(secret)
    for expected in (200, 401):
        client = TestClient(app)
        ticket = client.post("/api/login", json={"email": "eden@example.test", "password": PASSWORD}).json()["ticket"]
        assert client.post("/api/login/verify", json={"ticket": ticket, "code": code}).status_code == expected


def test_the_code_used_to_set_it_up_cannot_be_used_again_to_sign_in(app, editor):
    start = editor.send("POST", "/api/me/two-step/start", {"password": PASSWORD}).json()
    code = auth.totp_code(start["secret"])
    assert editor.send("POST", "/api/me/two-step/confirm", {"code": code}).status_code == 200
    client = TestClient(app)
    ticket = client.post("/api/login", json={"email": "eden@example.test", "password": PASSWORD}).json()["ticket"]
    assert client.post("/api/login/verify", json={"ticket": ticket, "code": code}).status_code == 401


def test_a_ticket_cannot_be_used_twice(app, editor):
    secret, recovery = turn_on(editor)
    client = TestClient(app)
    ticket = client.post("/api/login", json={"email": "eden@example.test", "password": PASSWORD}).json()["ticket"]
    assert client.post("/api/login/verify", json={"ticket": ticket, "code": recovery[0]}).status_code == 200
    assert TestClient(app).post("/api/login/verify", json={"ticket": ticket, "code": recovery[1]}).status_code == 401


def test_a_half_finished_sign_in_dies_when_the_password_is_reset_or_two_step_is_switched_off(app, admin, editor):
    secret, recovery = turn_on(editor)
    client = TestClient(app)
    ticket = client.post("/api/login", json={"email": "eden@example.test", "password": PASSWORD}).json()["ticket"]
    assert admin.send("POST", f"/api/admin/accounts/{editor.account['id']}/password", {"password": "a-brand-new-password-2"}).status_code == 200
    assert client.post("/api/login/verify", json={"ticket": ticket, "code": recovery[0]}).status_code == 401

    ticket = client.post("/api/login", json={"email": "eden@example.test", "password": "a-brand-new-password-2"}).json()["ticket"]
    assert admin.send("POST", f"/api/admin/accounts/{editor.account['id']}/two-step-reset").status_code == 200
    refused = client.post("/api/login/verify", json={"ticket": ticket, "code": recovery[1]})
    assert refused.status_code == 401 and client.get("/api/sync").status_code == 401


def test_sign_in_attempts_are_throttled_per_account_and_per_address(app, editor, monkeypatch):
    monkeypatch.setenv("CHASSIS_LIMIT_LOGIN_EMAIL", "3")
    client = TestClient(app)
    codes = [client.post("/api/login", json={"email": "someone@example.test", "password": "guess-number-%d" % n}).status_code for n in range(5)]
    assert codes == [401, 401, 401, 429, 429]
    assert client.post("/api/login", json={"email": "eden@example.test", "password": PASSWORD}).status_code == 200   # other accounts are not held up
    monkeypatch.setenv("CHASSIS_LIMIT_LOGIN_IP", "2")
    fresh = TestClient(app)
    codes = [fresh.post("/api/login", json={"email": "person-%d@example.test" % n, "password": "guess-guess-guess"}).status_code for n in range(4)]
    assert codes[-1] == 429
