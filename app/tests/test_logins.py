import json
from fastapi.testclient import TestClient

from chassis_app import auth
from conftest import PASSWORD, Signed, add_person, card


def test_pages_need_a_login(app):
    client = TestClient(app, follow_redirects=False)
    assert client.get("/").status_code == 303 and client.get("/").headers["location"] == "/login"
    assert client.get("/login").status_code == 200
    for path in ("/api/sync", "/api/docs/records", "/api/history", "/api/admin/accounts", "/api/session"):
        assert client.get(path).status_code == 401, path


def test_wrong_password_is_refused_and_repeated_tries_lock_the_account(app, connection):
    add_person(connection, "Eden Editor", "eden@example.test", "editor")
    client = TestClient(app)
    for _ in range(auth.MAX_FAILED):
        assert client.post("/api/login", json={"email": "eden@example.test", "password": "nope-nope-nope"}).status_code == 401
    assert client.post("/api/login", json={"email": "eden@example.test", "password": PASSWORD}).status_code == 429


def test_passwords_and_keys_are_not_stored_in_the_clear(app, connection):
    add_person(connection, "Eden Editor", "eden@example.test", "editor")
    _, key = auth.create_agent(connection, name="Hermes")
    Signed(app, "eden@example.test")
    dump = "\n".join(str(tuple(row)) for table in ("accounts", "sessions") for row in connection.execute(f"SELECT * FROM {table}"))
    assert PASSWORD not in dump and key not in dump


def test_writes_need_the_page_token(editor):
    reply = editor.client.put("/api/docs/records/venture-cedar", json=card())
    assert reply.status_code == 403 and reply.json()["error"]["code"] == "csrf"


def test_session_says_who_is_signed_in(editor):
    session = editor.get("/api/session").json()
    assert session["account"]["name"] == "Eden Editor" and session["account"]["role"] == "editor"
    assert session["account"]["person_id"].startswith("user-") and session["can_write"] is True


def test_each_person_gets_an_entry_in_the_people_list(admin):
    names = sorted(doc["data"]["name"] for doc in admin.get("/api/docs/users").json()["docs"])
    assert names == ["Avery Admin", "Eden Editor"]


def test_editor_cannot_reach_admin_or_agent_endpoints(editor):
    assert editor.get("/api/admin/accounts").status_code == 403
    assert editor.send("POST", "/api/admin/accounts", {"name": "X", "email": "x@example.test", "role": "admin", "password": PASSWORD}).status_code == 403
    assert editor.send("POST", "/api/admin/agents", {"name": "Hermes"}).status_code == 403
    assert editor.get("/api/agent/cards").status_code == 403


def test_admin_adds_a_person_who_can_then_sign_in(app, admin):
    made = admin.send("POST", "/api/admin/accounts", {"name": "Casey Consultant", "email": "casey@example.test", "role": "editor", "password": PASSWORD})
    assert made.status_code == 200, made.text
    casey = Signed(app, "casey@example.test")
    assert casey.send("PUT", "/api/docs/records/venture-cedar", card()).status_code == 200


def test_deactivated_person_is_signed_out(app, admin, editor):
    assert admin.send("POST", f"/api/admin/accounts/{editor.account['id']}/active", {"active": False}).status_code == 200
    assert editor.get("/api/sync").status_code == 401
    assert TestClient(app).post("/api/login", json={"email": "eden@example.test", "password": PASSWORD}).status_code == 401


def test_password_reset_signs_the_person_out(app, admin, editor):
    assert admin.send("POST", f"/api/admin/accounts/{editor.account['id']}/password", {"password": "a-brand-new-password-2"}).status_code == 200
    assert editor.get("/api/sync").status_code == 401
    assert Signed(app, "eden@example.test", "a-brand-new-password-2").get("/api/sync").status_code == 200


def test_short_password_is_refused(admin):
    reply = admin.send("POST", "/api/admin/accounts", {"name": "X", "email": "x@example.test", "role": "editor", "password": "short"})
    assert reply.status_code == 400


def test_logout_ends_the_session(editor):
    assert editor.send("POST", "/api/logout").status_code == 200
    assert editor.get("/api/sync").status_code == 401


def test_security_headers_are_set(app):
    headers = TestClient(app).get("/login").headers
    assert "script-src 'self'" in headers["content-security-policy"] and headers["x-frame-options"] == "DENY"


def test_a_comment_is_always_signed_by_the_person_who_wrote_it(admin, editor):
    """The canvas has a "commenting as" picker. The server ignores it."""
    admin.send("PUT", "/api/docs/records/venture-cedar", card())
    someone_else = admin.account["person_id"]
    made = editor.send("PUT", "/api/docs/comments/c1", {"data": {"card_id": "venture-cedar", "author": someone_else, "text": "Looks fine"}})
    assert made.status_code == 200 and made.json()["data"]["author"] == editor.account["person_id"]
    changed = editor.send("PATCH", "/api/docs/comments/c1", {"changes": {"author": someone_else, "text": "Edited"}})
    assert changed.json()["data"]["author"] == editor.account["person_id"]
    kept = admin.send("PUT", "/api/docs/comments/c1", {"data": {"card_id": "venture-cedar", "author": someone_else, "text": "Admin edit"}})
    assert kept.json()["data"]["author"] == editor.account["person_id"]


def test_an_editor_changes_only_their_own_entry_in_the_people_list(admin, editor):
    mine, theirs = editor.account["person_id"], admin.account["person_id"]
    assert editor.send("PATCH", f"/api/docs/users/{mine}", {"changes": {"name": "Eden E."}}).status_code == 200
    assert editor.send("PATCH", f"/api/docs/users/{theirs}", {"changes": {"name": "Not Avery"}}).status_code == 403
    assert editor.send("PUT", "/api/docs/users/user-invented", {"data": {"name": "Invented"}}).status_code == 403
    assert editor.send("DELETE", f"/api/docs/users/{mine}").status_code == 403
    assert admin.send("PATCH", f"/api/docs/users/{mine}", {"changes": {"role": "Assistant"}}).status_code == 200
    assert admin.get(f"/api/docs/users/{theirs}").json()["data"]["name"] == "Avery Admin"
    assert editor.send("PATCH", f"/api/docs/users/{mine}", {"changes": {"email": "ceo@example.test"}}).status_code == 403
    assert editor.send("PUT", f"/api/docs/users/{mine}", {"data": {"name": "Eden", "email": "ceo@example.test"}}).status_code == 403


def test_costly_endpoints_are_rate_limited_per_person(admin, editor, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    codes = [editor.send("POST", "/api/ai/sample", {"prompt": "hi"}).status_code for _ in range(22)]
    assert codes[:20] == [503] * 20 and codes[20:] == [429, 429]
    assert admin.send("POST", "/api/ai/sample", {"prompt": "hi"}).status_code == 503  # one person's limit is not another's


def test_writes_are_rate_limited(editor, monkeypatch):
    monkeypatch.setenv("CHASSIS_LIMIT_WRITES", "5")
    codes = [editor.send("PUT", f"/api/docs/records/card-{n}", card()).status_code for n in range(7)]
    assert codes == [200] * 5 + [429] * 2


def test_a_new_account_is_never_handed_someone_elses_people_entry(app, connection, admin, editor):
    """Even if an existing person's entry carries the newcomer's email, the newcomer gets their own."""
    mine = editor.account["person_id"]
    assert admin.send("PATCH", f"/api/docs/users/{mine}", {"changes": {"email": "newcomer@example.test"}}).status_code == 200
    made = admin.send("POST", "/api/admin/accounts", {"name": "New Comer", "email": "newcomer@example.test", "role": "editor", "password": PASSWORD})
    assert made.status_code == 200
    newcomer = Signed(app, "newcomer@example.test")
    assert newcomer.account["person_id"] != mine
    # an entry nobody owns yet (for example a person imported from the old canvas) is still picked up
    admin.send("PUT", "/api/docs/users/user-imported", {"data": {"name": "Imported Person", "email": "imported@example.test"}})
    admin.send("POST", "/api/admin/accounts", {"name": "Imported Person", "email": "imported@example.test", "role": "editor", "password": PASSWORD})
    assert Signed(app, "imported@example.test").account["person_id"] == "user-imported"


def test_the_public_health_check_says_nothing_about_the_data(app, admin):
    admin.send("PUT", "/api/docs/records/venture-cedar", card())
    assert set(TestClient(app).get("/healthz").json()) == {"ok", "release"}


def test_signing_out_needs_the_page_token(editor):
    assert editor.client.post("/api/logout").status_code == 403
    assert editor.get("/api/sync").status_code == 200
    assert editor.send("POST", "/api/logout").status_code == 200


def test_wrong_guesses_sent_at_the_same_moment_are_all_counted(app, connection):
    import threading
    add_person(connection, "Eden Editor", "eden@example.test", "editor")
    results = []
    def guess(n):
        try:
            auth.login(connection, "eden@example.test", f"wrong-guess-number-{n}")
        except auth.AuthError as exc:
            results.append(exc.status)
    threads = [threading.Thread(target=guess, args=(n,)) for n in range(auth.MAX_FAILED)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(results) == auth.MAX_FAILED
    with __import__("pytest").raises(auth.AuthError) as locked:
        auth.login(connection, "eden@example.test", PASSWORD)
    assert locked.value.status == 429


def test_password_hashes_use_the_strong_setting_and_older_ones_still_work(monkeypatch):
    monkeypatch.delenv("CHASSIS_SCRYPT_N")
    fresh = auth._hash_password("a-long-enough-password")
    assert fresh.startswith("scrypt$65536$") and auth._check_password("a-long-enough-password", fresh)
    assert not auth._check_password("a-different-password!", fresh)
    import base64, hashlib
    salt = b"0123456789abcdef"
    old = "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(hashlib.scrypt(b"an-older-password-1", salt=salt, n=2 ** 14, r=8, p=1, dklen=32)).decode()
    assert auth._check_password("an-older-password-1", old)


def test_odd_sign_in_input_is_an_ordinary_refusal_never_a_crash(app, connection):
    """A reviewer got a different answer for known and unknown emails by sending a number as the password."""
    add_person(connection, "Eden Editor", "eden@example.test", "editor")
    client = TestClient(app)
    for email in ("eden@example.test", "nobody@example.test", 7):
        for password in (123, None, ["x"]):
            assert client.post("/api/login", json={"email": email, "password": password}).status_code == 401
    signed = Signed(app, "eden@example.test")
    for token in ("caf\xe9", "\xff\xfe", ""):
        odd = signed.client.post("/api/logout", headers={"X-Chassis-CSRF": token.encode("latin-1")})
        assert odd.status_code == 403
        assert signed.client.put("/api/docs/records/venture-x", json=card(), headers={"X-Chassis-CSRF": token.encode("latin-1")}).status_code == 403
    assert signed.get("/api/sync").status_code == 200


def test_an_archived_people_entry_still_keeps_its_id_to_itself(app, connection, admin, editor):
    """A reviewer archived their own entry and the next person with the same name was given the same identity."""
    mine = editor.account["person_id"]
    assert editor.send("PUT", f"/api/docs/users/{mine}", {"data": {"name": "Eden Editor", "archived": True}}).status_code == 403
    assert editor.send("PATCH", f"/api/docs/users/{mine}", {"changes": {"archived": True}}).status_code == 403
    assert admin.send("PATCH", f"/api/docs/users/{mine}", {"changes": {"archived": True}}).status_code == 200   # even when an admin archives it
    admin.send("POST", "/api/admin/accounts", {"name": "Eden Editor", "email": "eden2@example.test", "role": "editor", "password": PASSWORD})
    assert Signed(app, "eden2@example.test").account["person_id"] != mine
    ids = [row["person_id"] for row in connection.execute("SELECT person_id FROM accounts WHERE person_id IS NOT NULL")]
    assert len(ids) == len(set(ids))


def test_half_a_character_or_an_odd_ticket_is_an_ordinary_refusal(app, connection):
    """A reviewer told known emails from unknown ones with half a character as the password, and crashed the code step."""
    add_person(connection, "Eden Editor", "eden@example.test", "editor")
    client = TestClient(app)
    half = '{"email": "%s", "password": "pass\\ud800word-long-enough"}'
    answers = {client.post("/api/login", content=half % email, headers={"Content-Type": "application/json"}).status_code
               for email in ("eden@example.test", "nobody@example.test")}
    assert answers == {401}
    for ticket, code in ((123, "000000"), (["x"], "000000"), ("t", 5), ("t", None), ("\\ud800", "000000"), ("t" * 5000, "000000")):
        raw = json.dumps({"ticket": ticket, "code": code}).replace("\\\\ud800", "\\ud800")
        assert client.post("/api/login/verify", content=raw, headers={"Content-Type": "application/json"}).status_code == 401
