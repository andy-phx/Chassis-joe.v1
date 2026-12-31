"""Drive the Manage page and the canvas additions in a real browser, against a real server.

    python tests/e2e/manage_check.py [shots_dir]

Uses made-up cards and a stand-in AI service on this machine. Checks: the admin screen adds a
person and an agent; two-step login is set up and then needed at the next sign-in; the Archive
button in the canvas hides a card and Manage restores it; History undoes a change; a routing
rule sends a step to a different lane and the card shows which lane ran; an editor cannot
change lanes.
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP))
from chassis_app import auth, db, store  # noqa: E402
from chassis_app.api import ensure_person_card  # noqa: E402

PORT, ENGINE_PORT = 8851, 8852
BASE = f"http://127.0.0.1:{PORT}"
PW = "manage-check-password-1"
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
engine_calls = []


class Engine(BaseHTTPRequestHandler):
    """A stand-in for an AI service that speaks the common chat-completions format."""
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        engine_calls.append({"path": self.path, "key": self.headers.get("Authorization"), "model": payload.get("model")})
        reply = json.dumps({"choices": [{"message": {"content": "- Lease renewal is due.\n- Vendor not yet called.\n- No blockers."}}],
                            "usage": {"prompt_tokens": 60, "completion_tokens": 20}}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(reply))); self.end_headers()
        self.wfile.write(reply)

    def log_message(self, *args):
        pass


def wait_until(check, seconds=10):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if check():
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def sign_in(browser, email, password, problems, code=None):
    page = browser.new_context(viewport={"width": 1440, "height": 900}).new_page()
    page.on("pageerror", lambda error: problems.append(f"{email}: script error: {error}"))
    page.goto(BASE + "/login")
    page.fill("#email", email); page.fill("#password", password); page.click("#go")
    if code:
        page.wait_for_selector("#code", state="visible")
        page.fill("#code", code()); page.click("#go")
    page.wait_for_url(BASE + "/")
    page.wait_for_selector(".react-flow__node", timeout=20000)
    return page


def main():
    shots = sys.argv[1] if len(sys.argv) > 1 else None
    folder = Path(tempfile.mkdtemp(prefix="chassis-manage-"))
    db_file = folder / "chassis.db"
    connection = db.connect(db_file); db.init(connection)
    for card_id, data in {
        "venture-cedar": {"type": "venture", "title": "Cedar Rentals", "notes": "Lease renewal due in March."},
        "init-launch": {"type": "initiative", "title": "Launch plan", "parent": "venture-cedar", "venture": "venture-cedar"},
        "task-call": {"type": "task", "title": "Call the vendor", "parent": "init-launch", "venture": "venture-cedar"},
        "venture-birch": {"type": "venture", "title": "Birch Kitchens"},
    }.items():
        store.put(connection, "records", card_id, data | {"status": "planned", "next_step": "", "owner": "", "depends_on": [], "body": ""}, store.SYSTEM, check_parent=False)
    for name, email, role in (("Avery Admin", "avery@example.test", "admin"), ("Eden Editor", "eden@example.test", "editor")):
        ensure_person_card(connection, auth.create_person(connection, name=name, email=email, role=role, password=PW), name=name, email=email, role_label="Member")

    engine = HTTPServer(("127.0.0.1", ENGINE_PORT), Engine)
    threading.Thread(target=engine.serve_forever, daemon=True).start()
    env = dict(os.environ, CHASSIS_DB=str(db_file), CHASSIS_INSECURE_COOKIE="1", PYTHONPATH=str(APP), CHEAP_LANE_KEY="cheap-key-for-the-check", CHASSIS_LANE_KEYS=f"CHEAP_LANE_KEY=127.0.0.1:{ENGINE_PORT}",
               NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    env.pop("ANTHROPIC_API_KEY", None)
    server = subprocess.Popen([sys.executable, "-m", "chassis_app.cli", "serve", "--port", str(PORT)], cwd=APP, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results, problems = {}, []
    try:
        assert wait_until(lambda: httpx.get(BASE + "/healthz", trust_env=False).status_code == 200)
        with sync_playwright() as play:
            browser = play.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
            admin = sign_in(browser, "avery@example.test", PW, problems)
            editor = sign_in(browser, "eden@example.test", PW, problems)

            # 1. The admin screen: add a person and an agent.
            admin.click("text=Manage"); admin.wait_for_url(BASE + "/manage*"); admin.click("#tab-people")
            admin.fill("#new-name", "Casey Consultant"); admin.fill("#new-email", "casey@example.test"); admin.fill("#new-password", PW); admin.click("#new-add")
            results["person_added_from_admin_screen"] = wait_until(lambda: admin.locator('tr[data-account="casey@example.test"]').count() == 1)
            casey = sign_in(browser, "casey@example.test", PW, problems)
            results["new_person_can_sign_in"] = casey.locator(".react-flow__node").count() > 0
            admin.fill("#new-agent", "Hermes"); admin.click("#agent-add")
            admin.wait_for_selector("#agent-key")
            key = admin.inner_text("#agent-key")
            results["agent_key_shown_once"] = key.startswith("chs_") and httpx.get(BASE + "/api/agent/cards", headers={"Authorization": f"Bearer {key}"}, trust_env=False).status_code == 200
            if shots:
                admin.screenshot(path=os.path.join(shots, "manage-people.png"), full_page=True)

            # 2. Two-step login: set it up, then it is needed at the next sign-in.
            editor.goto(BASE + "/manage#security"); editor.fill("#two-step-password", PW); editor.click("#two-step-start")
            editor.wait_for_selector("#two-step-secret")
            secret = editor.inner_text("#two-step-secret")
            results["qr_code_drawn"] = editor.locator(".qr svg").count() == 1
            editor.fill("#two-step-code", auth.totp_code(secret)); editor.click("#two-step-confirm")
            editor.wait_for_selector("#recovery-codes")
            results["recovery_codes_shown"] = len(editor.inner_text("#recovery-codes").split()) == 8
            if shots:
                editor.screenshot(path=os.path.join(shots, "manage-two-step.png"), full_page=True)
            editor.context.close()
            bare = browser.new_context().new_page()
            bare.goto(BASE + "/login"); bare.fill("#email", "eden@example.test"); bare.fill("#password", PW); bare.click("#go")
            bare.wait_for_selector("#code", state="visible")
            bare.goto(BASE + "/")
            results["password_alone_is_not_enough"] = bare.url.endswith("/login")
            editor = sign_in(browser, "eden@example.test", PW, problems, code=lambda: auth.totp_code(secret, at=time.time() + 30))  # a code works once
            results["signed_in_with_code"] = True

            # 3. Archive from the canvas, restore from Manage.
            before = editor.locator(".react-flow__node").count()
            editor.locator(".react-flow__node-venture", has_text="Birch Kitchens").first.click()
            editor.wait_for_selector(".chassis-archive button")
            editor.click(".chassis-archive button"); editor.click(".chassis-archive button")
            results["archive_button_hides_the_card"] = wait_until(lambda: editor.locator(".react-flow__node").count() == before - 1)
            results["other_person_sees_it_go"] = wait_until(lambda: casey.get_by_text("Birch Kitchens").count() == 0)
            editor.goto(BASE + "/manage#archive")
            editor.wait_for_selector('button[data-restore="venture-birch"]')
            if shots:
                editor.screenshot(path=os.path.join(shots, "manage-archive.png"), full_page=True)
            editor.click('button[data-restore="venture-birch"]')
            results["restore_brings_it_back"] = wait_until(lambda: casey.get_by_text("Birch Kitchens").count() > 0)

            # 4. History and undo.
            casey.evaluate("""async () => { const db = await window.claude.use('db'); const now = await window.chassisClient.api('GET', '/api/docs/records/venture-cedar');
                await db.doc('records/venture-cedar').update({ title: 'Wrong name typed by mistake', version: now.version + 1 }); }""")
            editor.click("#tab-history"); editor.wait_for_selector("#history-table")
            row = editor.locator("#history-table tr", has_text="Wrong name typed by mistake").first
            results["history_names_who_changed_it"] = "Casey Consultant" in row.inner_text()
            row.locator("button").click()
            results["undo_from_history"] = wait_until(lambda: casey.get_by_text("Cedar Rentals").count() > 0 and casey.get_by_text("Wrong name typed by mistake").count() == 0)

            # 5. Lanes: add a cheaper lane and a rule, run the step, see which lane ran.
            admin.click("#tab-lanes"); admin.wait_for_selector("#lane-save")
            admin.click("#lane-add")
            row = admin.locator("#lane-rows .lane").last
            for name, value in (("id", "cheap"), ("name", "Cheap model"), ("model", "small-1"), ("key_env", "CHEAP_LANE_KEY"), ("base_url", f"http://127.0.0.1:{ENGINE_PORT}/v1")):
                row.locator(f'[data-f="{name}"]').fill(value)
            row.locator('[data-f="type"]').select_option("openai")
            rule = admin.locator('.rule[data-id="short_input"]')
            rule.locator('[data-f="on"]').check(); rule.locator('[data-f="lane"]').fill("cheap")
            admin.click("#lane-save")
            results["lanes_saved_by_admin"] = wait_until(lambda: "Lanes saved" in admin.inner_text("#notice"))
            admin.wait_for_selector("#run-go")
            admin.select_option("#run-card", "venture-cedar"); admin.click("#run-go")
            admin.wait_for_selector("#run-result [data-run]")
            box = admin.locator("#run-result [data-run]")
            results["rule_sent_step_to_lane"] = box.get_attribute("data-lane")
            results["run_status"] = box.get_attribute("data-status")
            results["engine_called_with_lane_key"] = bool(engine_calls) and engine_calls[-1] == {"path": "/v1/chat/completions", "key": "Bearer cheap-key-for-the-check", "model": "small-1"}
            if shots:
                admin.screenshot(path=os.path.join(shots, "manage-lanes.png"), full_page=True)
            casey.locator(".react-flow__node-venture", has_text="Cedar Rentals").first.click()
            results["card_shows_which_lane_ran"] = wait_until(lambda: casey.get_by_text("lane: Cheap model").count() > 0)
            if shots:
                casey.screenshot(path=os.path.join(shots, "card-lane-comment.png"))

            # 6. An editor can look at lanes but not change them.
            editor.click("#tab-lanes"); editor.wait_for_selector("#run-go")
            results["editor_has_no_save_button"] = editor.locator("#lane-save").count() == 0
            results["editor_has_no_people_tab"] = editor.locator("#tab-people").count() == 0
            browser.close()
    finally:
        server.terminate(); engine.shutdown()
    results["page_problems"] = problems
    print(json.dumps(results, indent=2))
    wanted = {"rule_sent_step_to_lane": "cheap", "run_status": "done"}
    ok = not problems and all(results.get(k) == v for k, v in wanted.items()) and all(v for k, v in results.items() if k not in wanted and k != "page_problems")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
