"""The builder's own record of the dev folder: what was reviewed is what is kept, and what
is kept is what is promoted, byte for byte.

Why this exists. The coding agent can write anything into the dev folder, so nothing in that
folder may be trusted to describe itself. An earlier build used Git on the folder, and a
reviewer showed five ways the agent could use that to get past review (ignored folders,
symlinks, nested repositories, attribute files, programs Git runs). This module runs no
program on the dev folder and reads no settings from it. It only does three things:

1. Scan. Walk the folder itself, never following a link, and copy every file's bytes into
   the builder's own store. Anything that is not a plain file or folder (a link, a device,
   a nested ".git") is a problem, and a problem blocks Keep.
2. Compare. The review is drawn from two sets of stored bytes: the last kept version and
   the scan. Text is compared by this code. A file that cannot be shown line by line is
   named as such; it is never silently left out.
3. Write back. Discard and "take back" put the stored bytes back into the folder.

Promote does not read the dev folder at all. It takes the kept version out of the store.
So a file changed after the review, by the agent or by anything it left running, cannot
reach prod: Keep notices that the folder no longer matches what was reviewed and refuses.

Folders that are never recorded (and so can never reach prod through the builder):
node_modules, __pycache__, .pytest_cache, and *.pyc files.
"""
import difflib
import hashlib
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

SKIP_DIRS = {"node_modules", "__pycache__", ".pytest_cache"}
SKIP_SUFFIXES = (".pyc",)
FORBIDDEN_NAMES = {".git", ".gitmodules"}
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_FILES = 20000
MAX_SHOWN_BYTES = 200 * 1024
MAX_DEPTH = 40
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class VersionError(RuntimeError):
    pass


class ChangedSinceReview(VersionError):
    """The dev folder no longer matches what was shown for review."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Versions:
    def __init__(self, home, code):
        self.home, self.code = Path(home), Path(code)
        self.blobs = self.home / "blobs"
        self.log = self.home / "versions.jsonl"
        self.pending_file = self.home / "pending.json"

    # ---- the store ----

    def _put_blob(self, data):
        digest = hashlib.sha256(data).hexdigest()
        target = self.blobs / digest[:2] / digest
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            scratch = target.with_name(f"{digest}.{os.getpid()}.tmp")
            scratch.write_bytes(data)
            os.replace(scratch, target)
        return digest

    def _blob(self, digest):
        return (self.blobs / digest[:2] / digest).read_bytes()

    def _versions(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]

    def _manifest(self, version):
        return json.loads(self._blob(version["manifest"]))

    def _record(self, manifest, note):
        digest = self._put_blob(json.dumps(manifest, sort_keys=True).encode())
        at = _now()
        entry = {"id": hashlib.sha256(f"{digest}{at}{len(self._versions())}".encode()).hexdigest()[:10], "at": at, "note": note, "manifest": digest}
        with self.log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
        return entry

    # ---- reading the dev folder without trusting it ----

    def scan(self):
        """Read the whole dev folder into the store. Returns (manifest, problems)."""
        manifest, problems = {}, []
        try:
            top = os.open(self.code, DIR_FLAGS)
        except OSError as exc:
            raise VersionError(f"The dev folder could not be opened: {exc}")
        try:
            self._scan_dir(top, "", manifest, problems, 0)
        finally:
            os.close(top)
        return manifest, sorted(problems)

    def _scan_dir(self, fd, prefix, manifest, problems, depth):
        if depth > MAX_DEPTH:
            problems.append(f"{prefix or '.'}: folders nested too deep")
            return
        try:
            names = sorted(os.listdir(fd))
        except OSError as exc:
            problems.append(f"{prefix or '.'}: cannot be read ({exc.strerror})")
            return
        for name in names:
            path = prefix + name
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError as exc:
                problems.append(f"{path}: cannot be read ({exc.strerror})")
                continue
            if name in FORBIDDEN_NAMES:
                problems.append(f"{path}: a nested repository or its settings is not allowed")
                continue
            if stat.S_ISLNK(info.st_mode):
                problems.append(f"{path}: a link to somewhere else is not allowed")
            elif stat.S_ISDIR(info.st_mode):
                if name in SKIP_DIRS:
                    continue
                try:
                    child = os.open(name, DIR_FLAGS, dir_fd=fd)
                except OSError as exc:
                    problems.append(f"{path}: cannot be read ({exc.strerror})")
                    continue
                try:
                    self._scan_dir(child, path + "/", manifest, problems, depth + 1)
                finally:
                    os.close(child)
            elif stat.S_ISREG(info.st_mode):
                if name.endswith(SKIP_SUFFIXES):
                    continue
                if len(manifest) >= MAX_FILES:
                    problems.append(f"more than {MAX_FILES} files")
                    return
                data = self._read_file(name, fd, path, problems)
                if data is not None:
                    manifest[path] = {"sha": self._put_blob(data), "size": len(data), "exec": bool(info.st_mode & 0o111)}
            else:
                problems.append(f"{path}: only plain files and folders are allowed")

    def _read_file(self, name, fd, path, problems):
        try:
            handle = os.open(name, FILE_FLAGS, dir_fd=fd)
        except OSError as exc:
            problems.append(f"{path}: cannot be read ({exc.strerror})")
            return None
        try:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                problems.append(f"{path}: only plain files and folders are allowed")
                return None
            chunks, total = [], 0
            while True:
                chunk = os.read(handle, 1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_FILE_BYTES:
                    problems.append(f"{path}: larger than {MAX_FILE_BYTES // (1024 * 1024)} MB")
                    return None
                chunks.append(chunk)
            return b"".join(chunks)
        except OSError as exc:
            problems.append(f"{path}: cannot be read ({exc.strerror})")
            return None
        finally:
            os.close(handle)

    # ---- versions ----

    def exists(self):
        return bool(self._versions())

    def ensure(self):
        """Record the starting point on first use."""
        if self.exists():
            return
        self.home.mkdir(parents=True, exist_ok=True)
        manifest, problems = self.scan()
        if problems:
            raise VersionError("The dev folder holds things the builder will not record: " + "; ".join(problems[:5]))
        self._record(manifest, "Starting point before the first builder change")

    def head(self):
        versions = self._versions()
        return versions[-1]["id"] if versions else None

    def kept(self):
        versions = self._versions()
        return self._manifest(versions[-1]) if versions else {}

    def check(self):
        """Scan the dev folder now and store the result as the change waiting for review."""
        manifest, problems = self.scan()
        waiting = {"at": _now(), "manifest": manifest, "problems": problems}
        if manifest == self.kept() and not problems:
            self.pending_file.unlink(missing_ok=True)
            return None
        scratch = self.pending_file.with_suffix(".tmp")
        scratch.write_text(json.dumps(waiting), encoding="utf-8")
        os.replace(scratch, self.pending_file)
        return waiting

    def _waiting(self):
        if not self.pending_file.exists():
            return None
        return json.loads(self.pending_file.read_text(encoding="utf-8"))

    def changes(self):
        """[(path, 'added' | 'changed' | 'removed')] between the kept version and the waiting scan."""
        waiting = self._waiting()
        if waiting is None:
            return []
        old, new = self.kept(), waiting["manifest"]
        result = []
        for path in sorted(set(old) | set(new)):
            if path not in old:
                result.append((path, "added"))
            elif path not in new:
                result.append((path, "removed"))
            elif old[path] != new[path]:
                result.append((path, "changed"))
        return result

    def problems(self):
        waiting = self._waiting()
        return waiting["problems"] if waiting else []

    def pending(self):
        """Every file waiting for Keep or Discard, plus anything that is not allowed."""
        return [path for path, _ in self.changes()] + [f"NOT ALLOWED: {problem}" for problem in self.problems()]

    def _text(self, entry):
        """A file's lines if it can be shown, else None."""
        if entry is None:
            return []
        if entry["size"] > MAX_SHOWN_BYTES:
            return None
        data = self._blob(entry["sha"])
        if b"\x00" in data:
            return None
        try:
            return data.decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            return None

    def review(self):
        """Everything the reviewer needs: files, the lines that changed, what cannot be shown, what is not allowed."""
        waiting = self._waiting()
        if waiting is None:
            return {"files": [], "diff": "", "unshown": [], "problems": []}
        old, new = self.kept(), waiting["manifest"]
        parts, unshown = [], []
        for path, kind in self.changes():
            before, after = self._text(old.get(path)), self._text(new.get(path))
            if before is None or after is None:
                was = f"{old[path]['size']:,} bytes" if path in old else "not there"
                now = f"{new[path]['size']:,} bytes" if path in new else "removed"
                unshown.append(f"{path} ({kind}; {was} -> {now})")
                continue
            lines = list(difflib.unified_diff(before, after, "a/" + path if kind != "added" else "/dev/null",
                                              "b/" + path if kind != "removed" else "/dev/null", n=3))
            text = "".join(line if line.endswith("\n") else line + "\n" for line in lines)
            if old.get(path, {}).get("exec") != new.get(path, {}).get("exec") and kind == "changed":
                text = f"--- a/{path}\n+++ b/{path}\n(can be run as a program: {old[path]['exec']} -> {new[path]['exec']})\n" + text
            parts.append(text or f"--- a/{path}\n+++ b/{path}\n(empty file {kind})\n")
        return {"files": [path for path, _ in self.changes()], "diff": "".join(parts), "unshown": unshown, "problems": waiting["problems"]}

    def diff(self):
        return self.review()["diff"]

    def summary(self):
        counts = {"added": 0, "changed": 0, "removed": 0}
        for _, kind in self.changes():
            counts[kind] += 1
        review = self.review()
        plus = sum(1 for line in review["diff"].splitlines() if line.startswith("+") and not line.startswith("+++"))
        minus = sum(1 for line in review["diff"].splitlines() if line.startswith("-") and not line.startswith("---"))
        names = [path for path, _ in self.changes()]
        text = ", ".join(f"{count} {kind}" for kind, count in counts.items() if count) or "no files"
        text += " (" + ", ".join(names[:8]) + (", ..." if len(names) > 8 else "") + ")"
        text += f". {plus} lines added, {minus} removed."
        if review["unshown"]:
            text += f" {len(review['unshown'])} cannot be shown line by line."
        if review["problems"]:
            text += f" {len(review['problems'])} not allowed."
        return text

    def save(self, prompt):
        """Keep. Only what was shown for review is kept: the folder is read again and must match it exactly."""
        waiting = self._waiting()
        if waiting is None:
            return None
        manifest, problems = self.scan()
        if manifest != waiting["manifest"] or problems != waiting["problems"]:
            self.check()
            raise ChangedSinceReview("Dev changed after this review was shown. Look at the change again.")
        if problems:
            raise VersionError("This change holds things that are not allowed: " + "; ".join(problems[:5]) + ". Discard it.")
        files = [path for path, _ in self.changes()]
        entry = self._record(manifest, "builder: " + " ".join(prompt.split())[:70])
        self.pending_file.unlink(missing_ok=True)
        return {"version": entry["id"], "files": files}

    def discard(self):
        """Put the dev folder back exactly as the last kept version had it."""
        self._restore(self.kept())
        if self.check() is not None:
            raise VersionError("Some of the change could not be removed from dev: " + "; ".join(self.pending()[:5]))

    def undo_last(self):
        """Take back the most recent kept change, keeping the record that it happened."""
        versions = self._versions()
        if len(versions) < 2 or not versions[-1]["note"].startswith("builder:"):
            raise VersionError("There is no builder change left to take back.")
        earlier = self._manifest(versions[-2])
        self._restore(earlier)
        manifest, problems = self.scan()
        if manifest != earlier or problems:
            self.check()
            raise VersionError("That change could not be taken back cleanly.")
        entry = self._record(earlier, "took back: " + versions[-1]["note"])
        self.pending_file.unlink(missing_ok=True)
        return {"version": entry["id"], "took_back": versions[-1]["note"]}

    def materialize(self, target):
        """Write the kept version into an empty folder. This, not the dev folder, is what gets promoted."""
        target = Path(target)
        manifest = self.kept()
        for path, entry in manifest.items():
            file = target / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(self._blob(entry["sha"]))
            file.chmod(0o755 if entry["exec"] else 0o644)
        return len(manifest)

    # ---- writing back into the dev folder without following anything in it ----

    def _restore(self, manifest):
        top = os.open(self.code, DIR_FLAGS)
        try:
            self._clean_dir(top, "", manifest)
            for path, entry in sorted(manifest.items()):
                self._write_file(top, path, entry)
        finally:
            os.close(top)

    def _clean_dir(self, fd, prefix, manifest):
        """Remove everything under this folder that the manifest does not hold. Returns True if the folder is now unused."""
        wanted_dirs = {path[len(prefix):].split("/")[0] for path in manifest if path.startswith(prefix) and "/" in path[len(prefix):]}
        for name in os.listdir(fd):
            path = prefix + name
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    if name in SKIP_DIRS and name not in FORBIDDEN_NAMES:
                        continue
                    if name in wanted_dirs and name not in FORBIDDEN_NAMES:
                        child = os.open(name, DIR_FLAGS, dir_fd=fd)
                        try:
                            self._clean_dir(child, path + "/", manifest)
                        finally:
                            os.close(child)
                    else:
                        self._remove_tree(name, fd)
                elif path not in manifest or not stat.S_ISREG(info.st_mode):
                    if stat.S_ISREG(info.st_mode) and name.endswith(SKIP_SUFFIXES):
                        continue
                    os.unlink(name, dir_fd=fd)
            except OSError:
                continue   # whatever could not be removed is reported by the scan that follows

    def _remove_tree(self, name, parent):
        child = os.open(name, DIR_FLAGS, dir_fd=parent)
        try:
            for inner in os.listdir(child):
                info = os.stat(inner, dir_fd=child, follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    self._remove_tree(inner, child)
                else:
                    os.unlink(inner, dir_fd=child)
        finally:
            os.close(child)
        os.rmdir(name, dir_fd=parent)

    def _write_file(self, top, path, entry):
        parts = path.split("/")
        fd = os.dup(top)
        try:
            for part in parts[:-1]:
                try:
                    os.mkdir(part, 0o775, dir_fd=fd)
                    os.chmod(part, 0o2775, dir_fd=fd, follow_symlinks=False) if os.chmod in os.supports_follow_symlinks else None
                except FileExistsError:
                    pass
                child = os.open(part, DIR_FLAGS, dir_fd=fd)   # refuses a link put where a folder should be
                os.close(fd)
                fd = child
            name, mode = parts[-1], (0o775 if entry["exec"] else 0o664)
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISREG(info.st_mode):
                    current = self._read_file(name, fd, path, [])
                    if current is not None and hashlib.sha256(current).hexdigest() == entry["sha"] and bool(info.st_mode & 0o111) == entry["exec"]:
                        return
                os.unlink(name, dir_fd=fd)
            except FileNotFoundError:
                pass
            handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, mode, dir_fd=fd)
            try:
                os.write(handle, self._blob(entry["sha"]))
                os.fchmod(handle, mode)
            finally:
                os.close(handle)
        except OSError as exc:
            raise VersionError(f"{path} could not be put back: {exc.strerror}")
        finally:
            os.close(fd)
