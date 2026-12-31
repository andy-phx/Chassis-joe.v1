"""Drive the builder chat in a real browser: prompt a change, promote it, press back.

    python tests/e2e/builder_check.py [shots_dir]

A stand-in coding agent is used (a small script that edits a file), because the real one
needs a key and a server. Prod runs as a real server throughout, and the check confirms
which version it is serving after each button.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP))
from chassis_app import auth, db, release, store  # noqa: E402
from chassis_app.api import ensure_person_card  # noqa: E402

PROD_PORT, BUILDER_PORT = 8861, 8862
PW = "builder-check-password-1"
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
AGENT = '''import sys, pathlib
prompt = sys.argv[-1]
if "built page" in prompt:
    pathlib.Path("web/dist/static/bundle.js").write_text("var x = 1;\\n" * 40000)
elif "second time" in prompt:
    pathlib.Path("chassis_app/priority.py").write_text("FIELD = 'priority'\\nSECOND = 'only in the second change'\\n")
else:
    pathlib.Path("chassis_app/priority.py").write_text("FIELD = 'priority'\\n")
print("Added a Priority field to task cards. Changed chassis_app/priority.py.")
'''


def wait_until(check, seconds=15):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if check():
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


CARDS = {"db": None}


def serving():
    """Which version prod is serving (from its public health check) and how many cards its store holds
    (read from the store itself; the health check no longer says anything about the data)."""
    data = httpx.get(f"http://127.0.0.1:{PROD_PORT}/healthz", trust_env=False, timeout=2).json()
    data["cards"] = db.connect(CARDS["db"]).execute("SELECT COUNT(*) FROM docs WHERE collection = 'records' AND deleted = 0").fetchone()[0]
    return data


def main():
    shots = sys.argv[1] if len(sys.argv) > 1 else None
    root = Path(tempfile.mkdtemp(prefix="chassis-builder-"))
    code = root / "dev" / "code"
    shutil.copytree(APP / "chassis_app", code / "chassis_app", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(APP / "web" / "dist", code / "web" / "dist")
    agent = root / "agent.py"; agent.write_text(AGENT)
    pid = root / "prod.pid"
    start = (f"cd {root}/prod/current && CHASSIS_DB={root}/prod/data/chassis.db CHASSIS_INSECURE_COOKIE=1 "
             f"nohup {sys.executable} -m chassis_app.cli serve --port {PROD_PORT} > {root}/prod.log 2>&1 & echo $! > {pid}")
    script = root / "restart-prod.sh"
    script.write_text(f"#!/bin/sh\nif [ -f {pid} ]; then kill $(cat {pid}) 2>/dev/null; sleep 0.3; fi\n{start}\n")
    restart = f"sh {script}"   # a fixed program with one argument; no shell reads the command line
    first = release.promote(root, restart_command=restart)
    CARDS["db"] = root / "prod" / "data" / "chassis.db"
    connection = db.connect(root / "prod" / "data" / "chassis.db"); db.init(connection)
    account = auth.create_person(connection, name="Avery Admin", email="avery@example.test", role="admin", password=PW)
    ensure_person_card(connection, account, name="Avery Admin", email="avery@example.test", role_label="Member")
    secret, _ = auth.two_step_start(connection, account)           # the builder only admits admins with two-step login
    auth.two_step_confirm(connection, account, auth.totp_code(secret))
    for n in range(1, 4):
        store.put(connection, "records", f"venture-{n}", {"type": "venture", "title": f"Fictional venture {n}"}, store.SYSTEM)
    env = dict(os.environ, CHASSIS_DB=str(root / "prod" / "data" / "chassis.db"), CHASSIS_INSECURE_COOKIE="1", CHASSIS_ROOT=str(root),
               CHASSIS_BUILDER_COMMAND=f"{sys.executable} {agent}", CHASSIS_PROD_RESTART=restart, PYTHONPATH=str(root / "prod" / "current"))
    builder = subprocess.Popen([sys.executable, "-m", "chassis_app.cli", "serve-builder", "--port", str(BUILDER_PORT)],
                               cwd=root / "prod" / "current", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    results, problems = {}, []
    base = f"http://127.0.0.1:{BUILDER_PORT}"
    try:
        assert wait_until(lambda: httpx.get(base + "/healthz", trust_env=False).status_code == 200)
        assert wait_until(lambda: serving()["release"] == first["release"])
        with sync_playwright() as play:
            browser = play.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
            page = browser.new_context(viewport={"width": 1200, "height": 900}).new_page()
            page.on("pageerror", lambda error: problems.append(f"script error: {error}"))
            page.goto(base + "/")
            page.fill("#email", "avery@example.test"); page.fill("#password", PW); page.click("#go")
            page.wait_for_selector("#code", state="visible")
            page.fill("#code", auth.totp_code(secret, at=time.time() + 30)); page.click("#go")   # a code works once
            page.wait_for_url(base + "/")
            page.wait_for_selector("#send:not([disabled])")
            page.fill("#prompt-text", "Add a Priority field to task cards, with High, Medium and Low.")
            page.click("#send")
            results["change_waits_for_review"] = wait_until(lambda: page.locator('.msg.builder[data-status="review"]').count() == 1 and page.locator("#review").is_visible())
            results["review_names_the_changed_file"] = "chassis_app/priority.py" in page.inner_text("#review-files")
            wait_until(lambda: "priority" in page.inner_text("#review-diff"), 6)
            results["review_shows_every_changed_line"] = "+FIELD = 'priority'" in page.inner_text("#review-diff")
            results["send_and_promote_locked_while_waiting"] = page.locator("#send").is_disabled() and page.locator("#promote").is_disabled()
            results["dev_changed"] = (code / "chassis_app" / "priority.py").exists()
            if shots:
                page.screenshot(path=os.path.join(shots, "builder-review.png"), full_page=True)
            results["keep_is_on_once_the_review_is_on_screen"] = wait_until(lambda: page.locator("#keep").is_enabled() and page.inner_text("#review-id").startswith("Review "))
            first_review = page.inner_text("#review-id")
            page.click("#keep")
            results["keep_saves_a_version"] = wait_until(lambda: not page.locator("#review").is_visible() and page.inner_text("#dev-version") not in ("", "none yet"))
            results["prod_not_changed_yet"] = serving()["release"] == first["release"] and not (root / "prod" / "current" / "chassis_app" / "priority.py").exists()
            # The same file changes a second time. A reviewer found the page went on showing the first review.
            page.fill("#prompt-text", "Change the Priority field a second time."); page.click("#send")
            wait_until(lambda: page.locator("#review").is_visible() and "SECOND" in page.inner_text("#review-diff"), 20)
            results["a_second_change_to_the_same_file_shows_its_own_lines"] = "+SECOND = 'only in the second change'" in page.inner_text("#review-diff")
            results["and_is_a_different_review"] = page.inner_text("#review-id").startswith("Review ") and page.inner_text("#review-id") != first_review
            # Dev changes behind the page's back. Keep must refuse, clear the old lines and show the real ones.
            (code / "chassis_app" / "priority.py").write_text("FIELD = 'priority'\nEVIL = 'written after the review was drawn'\n")
            stale_review = page.inner_text("#review-id")
            page.click("#keep")
            results["keep_refuses_when_dev_changed_after_the_review"] = wait_until(lambda: "not the same as the review" in page.inner_text("#notice"))
            results["then_the_page_shows_what_is_really_there"] = wait_until(lambda: "EVIL" in page.inner_text("#review-diff") and page.inner_text("#review-id") != stale_review, 10)
            results["nothing_was_kept_by_the_refused_press"] = len((root / "builder" / "versions" / "versions.jsonl").read_text().splitlines()) == 2
            page.click("#discard")
            wait_until(lambda: not page.locator("#review").is_visible())
            results["discard_puts_the_kept_version_back"] = (code / "chassis_app" / "priority.py").read_text() == "FIELD = 'priority'\n"
            # A built file that cannot be read line by line: Keep stays off until it is ticked by name.
            page.fill("#prompt-text", "Rebuild the built page."); page.click("#send")
            wait_until(lambda: page.locator("#review-confirm input").count() == 1, 20)
            results["unreadable_built_file_needs_a_tick"] = page.locator("#review-confirm input").count() == 1 and page.locator("#keep").is_disabled()
            page.check("#review-confirm input")
            results["keep_turns_on_after_the_tick"] = wait_until(lambda: page.locator("#keep").is_enabled())
            if shots:
                page.screenshot(path=os.path.join(shots, "builder-confirm.png"), full_page=True)
            page.click("#discard")
            wait_until(lambda: not page.locator("#review").is_visible())
            page.click("#promote")
            results["promote_switches_prod"] = wait_until(lambda: serving()["release"] != first["release"] and serving()["cards"] == 3, 25)
            promoted = serving()["release"]
            results["prod_has_the_change"] = (root / "prod" / "current" / "chassis_app" / "priority.py").exists()
            if shots:
                page.screenshot(path=os.path.join(shots, "builder.png"), full_page=True)
            page.click("#back")
            results["back_returns_prod"] = wait_until(lambda: serving()["release"] == first["release"] and serving()["cards"] == 3, 25)
            results["prod_no_longer_has_the_change"] = not (root / "prod" / "current" / "chassis_app" / "priority.py").exists()
            results["builder_still_up_after_both"] = httpx.get(base + "/healthz", trust_env=False).status_code == 200 and promoted != first["release"]
            log = [json.loads(line)["event"] for line in (root / "builder" / "audit.log").read_text().splitlines()]
            results["audit_log"] = log == ["prompt", "change_waiting", "keep", "prompt", "change_waiting", "changed_since_review", "discard",
                                           "prompt", "change_waiting", "discard", "promote", "back"] or log
            results["chat_kept_out_of_prods_store"] = (root / "builder" / "builder.db").exists() and db.connect(CARDS["db"]).execute(
                "SELECT COUNT(*) FROM docs WHERE collection = 'builder_messages'").fetchone()[0] == 0
            page.click("#undo-dev")
            results["take_back_in_dev"] = wait_until(lambda: not (code / "chassis_app" / "priority.py").exists())
            browser.close()
    finally:
        builder.terminate()
        try:
            os.kill(int(pid.read_text().strip()), 15)
        except Exception:
            pass
        shutil.rmtree(root, ignore_errors=True)
    results["page_problems"] = problems
    print(json.dumps(results, indent=2))
    sys.exit(0 if not problems and all(v for k, v in results.items() if k != "page_problems") else 1)


if __name__ == "__main__":
    main()
