"""Drive a real browser against a running Chassis server.

    python tests/e2e/browser_check.py http://127.0.0.1:8811 ADMIN_EMAIL ADMIN_PASSWORD EDITOR_EMAIL EDITOR_PASSWORD [shots_dir]

It signs in as two people in two separate browsers and checks that the canvas draws the
cards, that one person's change appears on the other's screen, that an overwrite is
refused, and that the page raises no script or security-policy errors.
"""
import json
import os
import sys
import time

from playwright.sync_api import sync_playwright

CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")


def sign_in(browser, base, email, password, problems):
    context = browser.new_context(viewport={"width": 1440, "height": 900})
    page = context.new_page()
    page.on("pageerror", lambda error: problems.append(f"{email}: script error: {error}"))
    page.on("console", lambda message: problems.append(f"{email}: console {message.type}: {message.text}")
            if message.type == "error" and "fonts.g" not in message.text and "ERR_" not in message.text
            and "status of 409" not in message.text and "status of 403" not in message.text else None)
    page.goto(base + "/")
    assert page.url.endswith("/login"), page.url
    page.fill("#email", email)
    page.fill("#password", password)
    page.click("#go")
    page.wait_for_url(base + "/")
    page.wait_for_selector(".react-flow__node", timeout=20000)
    return page


def nodes(page):
    return page.locator(".react-flow__node").count()


def wait_until(check, seconds=8):
    """The server forbids evaluated strings in the page, so waiting is done from here."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if check():
            return True
        time.sleep(0.2)
    return False


def main():
    base, admin_email, admin_password, editor_email, editor_password = sys.argv[1:6]
    shots = sys.argv[6] if len(sys.argv) > 6 else None
    problems, results = [], {}
    with sync_playwright() as play:
        browser = play.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
        wrong = browser.new_context().new_page()
        wrong.goto(base + "/login")
        wrong.fill("#email", editor_email)
        wrong.fill("#password", "definitely-not-the-password")
        wrong.click("#go")
        assert wait_until(lambda: wrong.inner_text("#problem") != "")
        results["wrong_password_message"] = wrong.inner_text("#problem")
        assert wrong.url.endswith("/login")

        admin = sign_in(browser, base, admin_email, admin_password, problems)
        editor = sign_in(browser, base, editor_email, editor_password, problems)
        time.sleep(2)
        results["cards_drawn_admin"] = nodes(admin)
        results["cards_drawn_editor"] = nodes(editor)
        results["mode_label"] = admin.inner_text(".mode")
        results["signed_in_badge"] = editor.evaluate("window.chassisClient.state.account.name + ' / ' + window.chassisClient.state.account.role")
        results["me_is_signed_in_person"] = editor.evaluate("localStorage.getItem('chassis-me') === window.chassisClient.state.account.person_id")
        if shots:
            admin.screenshot(path=os.path.join(shots, "canvas-admin.png"))

        # One person adds a card through the same store calls the canvas makes; the other sees it without reloading.
        before = nodes(admin)
        editor.evaluate("""async () => { const db = await window.claude.use('db');
            await db.doc('records/venture-e2e-check').set({ id: 'venture-e2e-check', type: 'venture', title: 'E2E check venture',
              status: 'planned', next_step: '', parent: null, venture: 'venture-e2e-check', owner: '', depends_on: [], body: '', version: 1 }); }""")
        wait_until(lambda: nodes(admin) > before)
        results["live_update_seen_by_other_person"] = nodes(admin) == before + 1
        results["new_card_text_visible"] = admin.get_by_text("E2E check venture").count() > 0

        # Both try to change the same card from the same starting version; the second is refused.
        seen = admin.evaluate("window.chassisClient.api('GET', '/api/docs/records/venture-e2e-check').then(r => r.version)")
        attempt = """async ([title, version]) => { const db = await window.claude.use('db');
            try { await db.doc('records/venture-e2e-check').update({ title, version }); return 'saved'; } catch (e) { return e.code; } }"""
        first = admin.evaluate(attempt, ["Renamed by admin", seen + 1])
        second = editor.evaluate(attempt, ["Renamed by editor", seen + 1])
        results["overwrite_protection"] = [first, second]

        # A change someone else made a moment before your own save must still reach your screen.
        # (A reviewer found the earlier build could skip it for good.)
        card = """async ([id, title]) => { const db = await window.claude.use('db');
            await db.doc('records/' + id).set({ id, type: 'venture', title, status: 'planned', next_step: '', parent: null,
              venture: id, owner: '', depends_on: [], body: '', version: 1 }); }"""
        admin.evaluate("window.chassisClient.state.paused = true")
        editor.evaluate(card, ["venture-e2e-theirs", "E2E made by the editor"])
        admin.evaluate(card, ["venture-e2e-mine", "E2E made by the admin"])
        admin.evaluate("async () => { window.chassisClient.state.paused = false; await window.chassisClient.pull(); }")
        wait_until(lambda: admin.get_by_text("E2E made by the editor").count() > 0, 6)
        results["earlier_change_by_someone_else_not_missed"] = admin.get_by_text("E2E made by the editor").count() > 0

        # A save that names no version still cannot overwrite a newer change: the browser sends the version it last saw.
        wait_until(lambda: editor.get_by_text("E2E made by the admin").count() > 0, 6)
        editor.evaluate("window.chassisClient.state.paused = true")
        admin.evaluate("async () => { const db = await window.claude.use('db'); await db.doc('records/venture-e2e-theirs').update({ title: 'E2E renamed by the admin' }); }")
        blind = """async () => { const db = await window.claude.use('db');
            try { await db.doc('records/venture-e2e-theirs').update({ next_step: 'written from a stale screen' }); return 'saved'; } catch (e) { return e.code; } }"""
        results["stale_save_without_a_version"] = editor.evaluate(blind)
        editor.evaluate("async () => { window.chassisClient.state.paused = false; await window.chassisClient.pull(); }")
        results["same_save_after_catching_up"] = editor.evaluate(blind)
        for extra in ("venture-e2e-theirs", "venture-e2e-mine"):
            editor.evaluate("async id => { await window.chassisClient.pull(); const db = await window.claude.use('db'); await db.doc('records/' + id).delete(); }", extra)

        # The editor cannot reach admin features.
        results["editor_admin_status"] = editor.evaluate("fetch('/api/admin/accounts', {credentials: 'same-origin'}).then(r => r.status)")

        # The editor comments on a card through the canvas's own comment box.
        editor.locator(".react-flow__node-venture").first.click()
        editor.wait_for_selector('textarea[aria-label="New comment"]', timeout=8000)
        editor.fill('textarea[aria-label="New comment"]', "E2E check comment")
        editor.get_by_role("button", name="Post comment").click()
        wait_until(lambda: editor.get_by_text("E2E check comment").count() > 0)
        comments = admin.evaluate("window.chassisClient.api('GET', '/api/docs/comments').then(r => r.docs.map(d => d.data))")
        mine = [c for c in comments if c.get("text") == "E2E check comment"]
        editor_person = editor.evaluate("window.chassisClient.state.account.person_id")
        results["comment_posted_from_canvas"] = len(mine) == 1 and mine[0]["author"] == editor_person
        entry = admin.evaluate("window.chassisClient.api('GET', '/api/history?collection=comments&limit=1').then(r => r.entries[0].actor.name)")
        results["comment_history_names_the_person"] = entry
        if shots:
            editor.screenshot(path=os.path.join(shots, "comment-editor.png"))
        for comment in mine:
            admin.evaluate("async id => { const db = await window.claude.use('db'); await db.doc('comments/' + id).delete(); }", comment["id"])
        editor.keyboard.press("Escape")

        # Clean up, and check the delete reaches the other screen.
        editor.evaluate("async () => { const db = await window.claude.use('db'); await db.doc('records/venture-e2e-check').delete(); }")
        wait_until(lambda: nodes(admin) == before)
        results["delete_seen_by_other_person"] = nodes(admin) == before

        # Open a venture's own board by its address and confirm it draws.
        venture = admin.evaluate("window.chassisClient.api('GET', '/api/docs/records').then(r => r.docs.find(d => d.data.type === 'venture').id)")
        admin.goto(base + "/#/v/" + venture)
        time.sleep(1.5)
        results["venture_board_opens"] = "#/v/" in admin.url and admin.locator("#root").inner_text() != ""
        if shots:
            admin.screenshot(path=os.path.join(shots, "venture-board.png"))

        editor.click("text=Sign out")
        editor.wait_for_url(base + "/login")
        results["sign_out_returns_to_login"] = True
        browser.close()
    results["page_problems"] = problems
    print(json.dumps(results, indent=2))
    ok = (results["cards_drawn_admin"] > 0 and results["cards_drawn_admin"] == results["cards_drawn_editor"]
          and results["live_update_seen_by_other_person"] and results["overwrite_protection"] == ["saved", "conflict"]
          and results["earlier_change_by_someone_else_not_missed"] and results["stale_save_without_a_version"] == "conflict"
          and results["same_save_after_catching_up"] == "saved"
          and results["editor_admin_status"] == 403 and results["comment_posted_from_canvas"] and results["delete_seen_by_other_person"] and not problems)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
