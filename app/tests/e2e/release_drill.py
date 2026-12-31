"""Change, promote, back: run against a real prod server while a client keeps calling it.

    python tests/e2e/release_drill.py

It builds a throwaway dev and prod layout, starts prod as a real server, then:
1. promotes a small change from dev and confirms prod runs it with the same cards,
2. tries to promote a broken change and confirms prod never restarts,
3. presses back and confirms prod returns to the earlier version with the same cards.
A client calls prod five times a second throughout and the longest gap is reported.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP))
from chassis_app import db, release, store  # noqa: E402

PORT = 8822
URL = f"http://127.0.0.1:{PORT}/healthz"


def main():
    root = Path(tempfile.mkdtemp(prefix="chassis-drill-"))
    dev = root / "dev" / "code"
    shutil.copytree(APP / "chassis_app", dev / "chassis_app", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(APP / "web" / "dist", dev / "web" / "dist")
    pid_file = root / "prod.pid"
    start = (f"cd {root}/prod/current && CHASSIS_DB={root}/prod/data/chassis.db CHASSIS_INSECURE_COOKIE=1 "
             f"nohup {sys.executable} -m chassis_app.cli serve --port {PORT} > {root}/prod.log 2>&1 & echo $! > {pid_file}")
    script = root / "restart-prod.sh"
    script.write_text(f"#!/bin/sh\nif [ -f {pid_file} ]; then kill $(cat {pid_file}) 2>/dev/null; sleep 0.3; fi\n{start}\n")
    restart = f"sh {script}"   # a fixed program with one argument; no shell reads the command line

    first = release.promote(root, restart_command=restart)
    connection = db.connect(root / "prod" / "data" / "chassis.db")
    db.init(connection)
    for n in range(1, 6):
        store.put(connection, "records", f"venture-{n}", {"type": "venture", "title": f"Fictional venture {n}"}, store.SYSTEM)
    connection.close()

    samples, stop = [], threading.Event()

    def poll():
        with httpx.Client(timeout=1.0, trust_env=False) as client:
            while not stop.is_set():
                at = time.time()
                try:
                    data = client.get(URL).json()
                    samples.append((at, True, data.get("release"), data.get("cards")))
                except Exception:
                    samples.append((at, False, None, None))
                time.sleep(0.2)

    def cards():
        """Counted in the store itself. The public health check no longer says anything about the data."""
        look = db.connect(root / "prod" / "data" / "chassis.db")
        try:
            return look.execute("SELECT COUNT(*) FROM docs WHERE collection = 'records' AND deleted = 0").fetchone()[0]
        finally:
            look.close()

    def wait_for(release_id, seconds=15):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if samples and samples[-1][1] and samples[-1][2] == release_id:
                return True
            time.sleep(0.1)
        return False

    thread = threading.Thread(target=poll, daemon=True)
    thread.start()
    result = {"first_release_serving": wait_for(first["release"])}

    (dev / "chassis_app" / "priority_field.py").write_text("ADDED = 'a small change made in dev'\n")
    second = release.promote(root, restart_command=restart, note="add priority field")
    result["promoted_release_serving"] = wait_for(second["release"])
    result["cards_after_promote"] = cards()

    good_api = (dev / "chassis_app" / "api.py").read_text()
    (dev / "chassis_app" / "api.py").write_text("raise RuntimeError('a bad change')\n")
    before_bad = len(samples)
    try:
        release.promote(root, restart_command=restart)
        result["broken_change_refused"] = False
    except release.ReleaseError:
        result["broken_change_refused"] = True
    time.sleep(1)
    result["prod_untouched_by_broken_change"] = all(ok and rel == second["release"] for _, ok, rel, _ in samples[before_bad:])
    (dev / "chassis_app" / "api.py").write_text(good_api)

    went = release.back(root, restart_command=restart)
    result["back_returns_to_first_release"] = went["release"] == first["release"] and wait_for(first["release"])
    result["cards_after_back"] = cards()
    time.sleep(1)
    stop.set()
    thread.join()

    gaps, run = [], 0
    for index, (at, ok, _, _) in enumerate(samples):
        if not ok and (index == 0 or samples[index - 1][1]):
            run = at
        if ok and index and not samples[index - 1][1]:
            gaps.append(round(at - run, 2))
    result["calls_made"] = len(samples)
    result["calls_failed"] = sum(1 for _, ok, _, _ in samples if not ok)
    result["restart_gaps_seconds"] = gaps
    result["prod_data_kept"] = result["cards_after_promote"] == 5 and result["cards_after_back"] == 5
    try:
        os.kill(int(pid_file.read_text().strip()), signal.SIGTERM)
    except Exception:
        pass
    shutil.rmtree(root, ignore_errors=True)
    print(json.dumps(result, indent=2))
    ok = all(result[key] for key in ("first_release_serving", "promoted_release_serving", "broken_change_refused",
                                     "prod_untouched_by_broken_change", "back_returns_to_first_release", "prod_data_kept"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
