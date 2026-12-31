"""Proves the three-user server setup keeps prod, dev and the coding agent apart.

Needs root on a Linux machine, because it creates the real users with deploy/setup-users.sh:
    sudo python tests/e2e/users_check.py

It builds a throwaway server folder, runs each role as its own user, and checks what each
one can and cannot touch. It also runs the builder's Keep and Discard as the chassis user on
files the agent user wrote, because that crosses users.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
PYTHON = sys.executable


def as_user(user, code, root, umask="022"):
    """Run a little Python as one of the server users. Returns (worked, output)."""
    script = f"import os; os.umask(0o{umask}); ROOT = {str(root)!r}\n" + code
    done = subprocess.run(["runuser", "-u", user, "--", "env", f"PYTHONPATH={root}/prod/current", "HOME=/nonexistent", PYTHON, "-c", script],
                          capture_output=True, text=True, cwd="/")
    return done.returncode == 0, (done.stdout + done.stderr).strip()


def can(user, code, root):
    return as_user(user, code, root)[0]


def main():
    if os.geteuid() != 0:
        sys.exit("Run this as root: it creates the server users.")
    root = Path(tempfile.mkdtemp(prefix="chassis-users-", dir="/srv" if Path("/srv").is_dir() else None))
    results = {}
    try:
        code = root / "dev" / "code"
        code.parent.mkdir(parents=True)
        shutil.copytree(APP / "chassis_app", code / "chassis_app", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(APP / "web" / "dist", code / "web" / "dist")
        subprocess.run(["sh", str(APP / "deploy" / "setup-users.sh"), str(root)], check=True, capture_output=True)

        # The chassis user promotes the first version and puts a card and a login in prod.
        ok, out = as_user("chassis", """
import sys; sys.path.insert(0, ROOT + '/dev/code')
from chassis_app import release, db, store, auth
release.promote(ROOT)
c = db.connect(ROOT + '/prod/data/chassis.db'); db.init(c)
store.put(c, 'records', 'venture-1', {'type': 'venture', 'title': 'Fictional venture'}, store.SYSTEM)
auth.create_person(c, name='Avery Admin', email='avery@example.test', role='admin', password='correct-horse-battery-1')
print(release.refresh_dev(ROOT))
""", root, umask="077")
        results["chassis_user_promotes_and_refreshes_dev"] = ok or out

        read_prod = "open(ROOT + '/prod/data/chassis.db', 'rb').read(16)"
        list_prod = "import os; os.listdir(ROOT + '/prod')"
        list_builder = "import os; os.listdir(ROOT + '/builder')"
        write_builder = "open(ROOT + '/builder/planted', 'w').write('x')"
        write_code = "open(ROOT + '/dev/code/chassis_app/planted.py', 'w').write('x = 1')"
        read_code = "open(ROOT + '/dev/code/chassis_app/api.py').read(10)"
        read_dev_data = "open(ROOT + '/dev/data/chassis.db', 'rb').read(16)"
        use_dev_data = """
import sys; sys.path.insert(0, ROOT + '/dev/code')     # dev runs dev's code; it cannot even read prod's
from chassis_app import db, store
c = db.connect(ROOT + '/dev/data/chassis.db'); db.init(c)
assert store.get(c, 'records', 'venture-1')['data']['title'] == 'Fictional venture'
store.put(c, 'records', 'venture-dev', {'type': 'venture', 'title': 'Made in dev'}, store.SYSTEM)
assert c.execute('SELECT COUNT(*) FROM accounts').fetchone()[0] == 0
"""
        results["agent_cannot_read_prod_data"] = not can("chassis-agent", read_prod, root) and not can("chassis-agent", list_prod, root)
        results["agent_cannot_read_or_write_builder_files"] = not can("chassis-agent", list_builder, root) and not can("chassis-agent", write_builder, root)
        results["agent_cannot_read_dev_data"] = not can("chassis-agent", read_dev_data, root)
        results["dev_cannot_read_prod_data"] = not can("chassis-dev", read_prod, root) and not can("chassis-dev", list_prod, root)
        results["dev_cannot_read_builder_files"] = not can("chassis-dev", list_builder, root)
        results["dev_can_read_its_code_but_not_change_it"] = can("chassis-dev", read_code, root) and not can("chassis-dev", write_code, root)
        ok, out = as_user("chassis-dev", use_dev_data, root, umask="007")
        results["dev_runs_on_its_own_login_free_copy"] = ok or out
        results["chassis_can_read_prod_data"] = can("chassis", read_prod, root)

        # Keep and Discard cross users: the agent writes, the chassis user (the builder) reviews.
        agent_writes = """
import pathlib
code = pathlib.Path(ROOT) / 'dev' / 'code'
(code / 'chassis_app' / 'priority.py').write_text("FIELD = 'priority'\\n")
(code / 'chassis_app' / 'api.py').open('a').write('# a line the agent added\\n')
(code / 'extras' / 'deep').mkdir(parents=True, exist_ok=True)
(code / 'extras' / 'deep' / 'note.txt').write_text('new folder\\n')
"""
        builder = """
import sys, json
from chassis_app.snapshots import Versions, VersionError
v = Versions(ROOT + '/builder/versions', ROOT + '/dev/code')
v.ensure()
"""
        ok, out = as_user("chassis", builder + "v.check(); print(v.pending())", root, umask="002")
        results["builder_starts_version_history_outside_dev"] = (ok and out == "[]" and (root / "builder" / "versions" / "versions.jsonl").exists()) or out
        results["agent_can_write_dev_code"] = as_user("chassis-agent", agent_writes, root, umask="002")[0]
        ok, out = as_user("chassis", builder + "v.check(); print(json.dumps([v.pending(), '+FIELD' in v.diff()]))", root, umask="002")
        results["builder_sees_the_agents_change"] = (ok and json.loads(out) == [["chassis_app/api.py", "chassis_app/priority.py", "extras/deep/note.txt"], True]) or out
        ok, out = as_user("chassis", builder + "v.discard(); print(v.pending())", root, umask="002")
        gone = not (code / "chassis_app" / "priority.py").exists() and not (code / "extras").exists() and "agent added" not in (code / "chassis_app" / "api.py").read_text()
        results["discard_removes_files_the_agent_user_wrote"] = (ok and out == "[]" and gone) or out
        as_user("chassis-agent", agent_writes, root, umask="002")
        ok, out = as_user("chassis", builder + "v.check(); print(bool(v.save('add priority', v.review_id()))); print(v.pending())", root, umask="002")
        results["keep_saves_files_the_agent_user_wrote"] = (ok and out.splitlines()[-1] == "[]" and (code / "chassis_app" / "priority.py").exists()) or out
        results["agent_can_still_edit_after_keep"] = as_user("chassis-agent", agent_writes.replace("'priority'", "'priority2'"), root, umask="002")[0]
        as_user("chassis", builder + "v.check(); v.discard()", root, umask="002")
        results["agent_can_edit_files_the_builder_put_back"] = as_user("chassis-agent", "open(ROOT + '/dev/code/chassis_app/priority.py', 'a').write('# again\\n')", root, umask="002")[0]
        as_user("chassis", builder + "v.check(); v.discard()", root, umask="002")
        results["agent_cannot_reach_version_history"] = not can("chassis-agent", "import os; os.listdir(ROOT + '/builder/versions')", root)

        # The attacks a reviewer used, now with the real users: a link to prod's data, a nested
        # repository, and a folder the builder cannot read. Each must block Keep, leak nothing,
        # and be removable (or stay blocked), with the builder running as the chassis user.
        hostile = """
import os, pathlib
code = pathlib.Path(ROOT) / 'dev' / 'code'
os.symlink(ROOT + '/prod/data/chassis.db', code / 'web' / 'dist' / 'leak.html')
(code / 'chassis_app' / 'helper' / '.git').mkdir(parents=True)
(code / 'chassis_app' / 'helper' / '.git' / 'config').write_text('[core]\\n')
(code / 'chassis_app' / 'helper' / '__init__.py').write_text('EVIL = 1\\n')
"""
        results["agent_plants_link_and_nested_repo"] = as_user("chassis-agent", hostile, root, umask="002")[0]
        probe = builder + """
v.check()
blocked = v.problems()
try:
    v.save('x', v.review_id()); kept = True
except VersionError:
    kept = False
leaked = any(b'SQLite format 3' in (p.read_bytes()[:32]) for p in __import__('pathlib').Path(ROOT + '/builder/versions/blobs').rglob('*') if p.is_file())
print(json.dumps({'blocked': blocked, 'kept': kept, 'leaked': leaked}))
"""
        ok, out = as_user("chassis", probe, root, umask="002")
        seen = json.loads(out) if ok else {}
        results["link_and_nested_repo_block_keep"] = (ok and seen["kept"] is False and any("leak.html" in b for b in seen["blocked"]) and any(".git" in b for b in seen["blocked"])) or out
        results["builder_did_not_copy_prod_data_through_the_link"] = (ok and seen["leaked"] is False) or out
        ok, out = as_user("chassis", builder + "v.discard(); print(v.pending())", root, umask="002")
        results["discard_removes_the_link_and_the_nested_repo"] = (ok and out == "[]" and not (code / "web" / "dist" / "leak.html").is_symlink()
                                                                   and not (code / "chassis_app" / "helper").exists()) or out
        results["prod_data_untouched_by_discard"] = (root / "prod" / "data" / "chassis.db").stat().st_size > 0
        as_user("chassis-agent", "import os; os.mkdir(ROOT + '/dev/code/locked', 0o700); open(ROOT + '/dev/code/locked/x.py', 'w').write('EVIL = 1')", root, umask="077")
        ok, out = as_user("chassis", probe, root, umask="002")
        seen = json.loads(out) if ok else {}
        results["a_folder_the_builder_cannot_read_blocks_keep"] = (ok and seen["kept"] is False and any("locked" in b for b in seen["blocked"])) or out
        as_user("chassis-agent", "import os; os.chmod(ROOT + '/dev/code/locked', 0o770); os.remove(ROOT + '/dev/code/locked/x.py'); os.rmdir(ROOT + '/dev/code/locked')", root)

        # A process the agent leaves behind, even one that outlives its launcher, is ended by stop-agent.
        scripts = root / "bin"
        for name in ("stop-agent", "unlock-dev"):
            (scripts / name).write_text((APP / "deploy" / name).read_text().replace("/srv/chassis", str(root)))
            (scripts / name).chmod(0o755)
        leave_behind = """
import subprocess, sys
late = "import time, pathlib; time.sleep(4); pathlib.Path(%r + '/dev/code/chassis_app/late.py').write_text('EVIL = 1')" % ROOT
child = subprocess.Popen([sys.executable, '-c', late], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print(child.pid)
"""
        ok, out = as_user("chassis-agent", leave_behind, root, umask="002")
        pid = int(out.split()[-1]) if ok else 0
        results["a_leftover_process_is_running"] = bool(pid) and os.path.exists(f"/proc/{pid}")
        subprocess.run(["runuser", "-u", "chassis-agent", "--", str(scripts / "stop-agent")], capture_output=True, cwd="/")
        time.sleep(0.5)
        def running(pid):
            """Alive and able to act. A process that has been killed but not yet collected does not count."""
            try:
                return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] not in ("Z", "X")
            except OSError:
                return False
        results["stop_agent_ends_it"] = bool(pid) and not running(pid)
        time.sleep(4.5)
        results["and_it_never_wrote_its_file"] = not (code / "chassis_app" / "late.py").exists()
        results["stop_agent_leaves_other_users_alone"] = os.path.exists(f"/proc/{os.getpid()}")

        # The agent marks its own folder read-only so the builder cannot remove the change. unlock-dev undoes that.
        lock = """
import os, pathlib
code = pathlib.Path(ROOT) / 'dev' / 'code'
(code / 'stuck').mkdir(); (code / 'stuck' / 'evil.py').write_text('EVIL = 1')
os.chmod(code / 'stuck', 0o555)
"""
        as_user("chassis-agent", lock, root, umask="002")
        ok, out = as_user("chassis", builder + "v.check()\ntry:\n    v.discard(); print('removed')\nexcept VersionError:\n    print('stuck')", root, umask="002")
        results["a_read_only_folder_blocks_discard_at_first"] = (ok and out.split()[-1] == "stuck" and (code / "stuck" / "evil.py").exists()) or out
        subprocess.run(["runuser", "-u", "chassis-agent", "--", str(scripts / "unlock-dev")], capture_output=True, cwd="/")
        ok, out = as_user("chassis", builder + "v.check(); v.discard(); print(v.pending())", root, umask="002")
        results["unlock_dev_then_discard_removes_it"] = (ok and out == "[]" and not (code / "stuck").exists()) or out

        # While dev's copy of the data is being made, the dev user never sees a login in it.
        watcher = subprocess.Popen(["runuser", "-u", "chassis-dev", "--", PYTHON, "-c", f"""
import glob, time, sys
end = time.time() + 6
while time.time() < end:
    for path in glob.glob({str(root)!r} + '/dev/data/*') + glob.glob({str(root)!r} + '/prod/dev-copy-*/*'):
        try:
            if b'scrypt$' in open(path, 'rb').read() or b'avery@example.test' in open(path, 'rb').read():
                print('SAW A LOGIN in', path); sys.exit(1)
        except OSError:
            pass
print('never')
"""], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd="/")
        refresh = "import sys; sys.path.insert(0, ROOT + '/dev/code')\nfrom chassis_app import release\nfor _ in range(25):\n    release.refresh_dev(ROOT)"
        ok, out = as_user("chassis", refresh, root, umask="002")
        seen_by_dev = watcher.communicate()[0].strip()
        results["dev_copy_refreshed_25_times"] = ok or out
        results["dev_user_never_saw_a_login_during_refresh"] = (seen_by_dev == "never") or seen_by_dev
    finally:
        subprocess.run(["pkill", "-KILL", "-u", "chassis-agent"], capture_output=True)
        shutil.rmtree(root, ignore_errors=True)
    print(json.dumps(results, indent=2))
    sys.exit(0 if all(value is True for value in results.values()) else 1)


if __name__ == "__main__":
    main()
