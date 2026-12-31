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

Rules that keep the review honest:
- Every review has an id made from its exact content. Keep must name the id of the review the
  person was looking at. Any other id is refused.
- Source files must be readable. A changed file that is not plain text, or is too large to
  show, blocks Keep, unless it is a built page file (web/dist) or an image or font. Those are
  named, and Keep needs each one confirmed by name.
- A change too large to show in full blocks Keep. Nothing is ever cut from a review.
- Invisible and direction-changing characters are drawn as <U+XXXX> and need confirming.
- Compiled Python caches are deleted from dev before every scan: they are code nobody can read.
- node_modules is never recorded, and so can never reach prod through the builder.
"""
import difflib
import hashlib
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path

SKIP_DIRS = {"node_modules"}
CACHE_DIRS = {"__pycache__", ".pytest_cache"}
CACHE_SUFFIXES = (".pyc", ".pyo")
SKIP_SUFFIXES = ()
MAX_TOTAL_BYTES = 300 * 1024 * 1024
MAX_REVIEW_CHARS = 1_500_000
MAX_PATH_CHARS = 400
# Files that may change without being readable line by line, if the reviewer confirms each by name.
OPAQUE_FOLDERS = ("web/dist/",)
OPAQUE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".woff", ".woff2", ".ttf")
# Characters that can make code read differently from how it runs.
HIDDEN_CHARS = {chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0x2060, 0xFEFF, 0x00AD)}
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

    # ---- reading a folder without trusting it ----

    def scan(self, folder=None, tidy=True):
        """Read a whole folder into the store. Returns (manifest, problems).

        tidy=True (the dev folder) first deletes compiled Python caches. With tidy=False (a
        release that is already live) caches are simply left out.
        """
        manifest, problems, used = {}, [], [0]
        try:
            top = os.open(folder or self.code, DIR_FLAGS)
        except OSError as exc:
            raise VersionError(f"The folder could not be opened: {exc}")
        try:
            self._scan_dir(top, "", manifest, problems, 0, used, tidy)
        finally:
            os.close(top)
        return manifest, sorted(set(problems))

    @staticmethod
    def _shown(name):
        """A file name made safe to show: broken bytes and control characters are replaced."""
        text = name.encode("utf-8", "replace").decode("utf-8", "replace")
        return "".join(ch if ch.isprintable() else "?" for ch in text)[:200]

    def _scan_dir(self, fd, prefix, manifest, problems, depth, used, tidy):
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
                name.encode("utf-8")
                plain = name.isprintable()
            except UnicodeError:
                plain = False
            if not plain or len(path) > MAX_PATH_CHARS:
                problems.append(f"{self._shown(path)}: a file name with broken or invisible characters, or one that is too long, is not allowed")
                continue
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError as exc:
                problems.append(f"{path}: cannot be read ({exc.strerror})")
                continue
            if name in FORBIDDEN_NAMES:
                problems.append(f"{path}: a nested repository or its settings is not allowed")
                continue
            is_cache = (stat.S_ISDIR(info.st_mode) and name in CACHE_DIRS) or (stat.S_ISREG(info.st_mode) and name.endswith(CACHE_SUFFIXES))
            if is_cache:
                if not tidy:
                    continue
                try:   # compiled code nobody can review: remove it; Python makes it again when needed
                    self._remove_tree(name, fd) if stat.S_ISDIR(info.st_mode) else os.unlink(name, dir_fd=fd)
                except (OSError, VersionError):
                    problems.append(f"{path}: a compiled cache that could not be cleared")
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
                    self._scan_dir(child, path + "/", manifest, problems, depth + 1, used, tidy)
                finally:
                    os.close(child)
            elif stat.S_ISREG(info.st_mode):
                if len(manifest) >= MAX_FILES:
                    problems.append(f"more than {MAX_FILES} files")
                    return
                if used[0] > MAX_TOTAL_BYTES:
                    problems.append(f"more than {MAX_TOTAL_BYTES // (1024 * 1024)} MB in total")
                    return
                data = self._read_file(name, fd, path, problems)
                if data is not None:
                    used[0] += len(data)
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

    def ensure(self, baseline=None):
        """Record the starting point on first use.

        The starting point is what prod already runs (`baseline`, a live release), so anything
        in dev that prod does not have shows up as a change to review. Only when there is no
        release yet is dev itself taken as the start.
        """
        if self.exists():
            return
        self.home.mkdir(parents=True, exist_ok=True)
        if baseline is not None and Path(baseline).is_dir():
            manifest, problems = self.scan(folder=baseline, tidy=False)
            note = "Starting point: the version prod was running"
        else:
            manifest, problems = self.scan()
            note = "Starting point before the first builder change"
        if problems:
            raise VersionError("The starting folder holds things the builder will not record: " + "; ".join(problems[:5]))
        self._record(manifest, note)

    def head(self):
        versions = self._versions()
        return versions[-1]["id"] if versions else None

    def kept(self):
        versions = self._versions()
        return self._manifest(versions[-1]) if versions else {}

    @staticmethod
    def _opaque_allowed(path):
        return path.startswith(OPAQUE_FOLDERS) or path.lower().endswith(OPAQUE_SUFFIXES)

    def _text(self, entry):
        """A file's lines if it can be shown, else None. Also says whether it holds hidden characters."""
        if entry is None:
            return [], False
        if entry["size"] > MAX_SHOWN_BYTES:
            return None, False
        data = self._blob(entry["sha"])
        if b"\x00" in data:
            return None, False
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return None, False
        hidden = any(ch in HIDDEN_CHARS for ch in text)
        if hidden:
            text = "".join(f"<U+{ord(ch):04X}>" if ch in HIDDEN_CHARS else ch for ch in text)
        return text.splitlines(keepends=True), hidden

    def _changes(self, old, new):
        result = []
        for path in sorted(set(old) | set(new)):
            if path not in old:
                result.append((path, "added"))
            elif path not in new:
                result.append((path, "removed"))
            elif old[path] != new[path]:
                result.append((path, "changed"))
        return result

    def _build_review(self, manifest, problems):
        """Turn a scan into the review: what changed, every line, what needs confirming, what blocks Keep."""
        old, problems = self.kept(), list(problems)
        parts, confirm, size = [], [], 0
        for path, kind in self._changes(old, manifest):
            (before, hid_before), (after, hid_after) = self._text(old.get(path)), self._text(manifest.get(path))
            if before is None or after is None:
                was = f"{old[path]['size']:,} bytes" if path in old else "not there"
                now = f"{manifest[path]['size']:,} bytes" if path in manifest else "removed"
                if kind == "removed" or self._opaque_allowed(path):
                    confirm.append({"path": path, "why": f"{kind}; cannot be shown line by line ({was} -> {now})"})
                else:
                    problems.append(f"{path}: {kind}, but it is not plain text or is too large to show ({was} -> {now}). Source files must be readable.")
                continue
            if hid_after:
                confirm.append({"path": path, "why": "holds invisible or direction-changing characters, drawn as <U+....> in the lines below"})
            lines = list(difflib.unified_diff(before, after, "a/" + path if kind != "added" else "/dev/null",
                                              "b/" + path if kind != "removed" else "/dev/null", n=3))
            text = "".join(line if line.endswith("\n") else line + "\n" for line in lines)
            if old.get(path, {}).get("exec") != manifest.get(path, {}).get("exec") and kind == "changed":
                text = f"--- a/{path}\n+++ b/{path}\n(can be run as a program: {old[path]['exec']} -> {manifest[path]['exec']})\n" + text
            text = text or f"--- a/{path}\n+++ b/{path}\n(empty file {kind})\n"
            size += len(text)
            if size > MAX_REVIEW_CHARS:
                problems.append("This change is too large to show in full. Discard it and ask for smaller steps.")
                parts.append("\n(The rest is not shown. Keep is blocked: nothing is kept that was not shown.)\n")
                break
            parts.append(text)
        problems = sorted(set(problems))
        files = [path for path, _ in self._changes(old, manifest)]
        summary = json.dumps([self.head(), manifest, problems, confirm], sort_keys=True).encode()
        return {"id": hashlib.sha256(summary).hexdigest()[:16], "at": _now(), "manifest": manifest, "problems": problems,
                "confirm": confirm, "files": files, "diff": "".join(parts)}

    def check(self):
        """Scan the dev folder now and store the result as the change waiting for review."""
        manifest, problems = self.scan()
        if manifest == self.kept() and not problems:
            self.pending_file.unlink(missing_ok=True)
            return None
        waiting = self._build_review(manifest, problems)
        scratch = self.pending_file.with_suffix(".tmp")
        scratch.write_text(json.dumps(waiting), encoding="utf-8")
        os.replace(scratch, self.pending_file)
        return waiting

    def _waiting(self):
        if not self.pending_file.exists():
            return None
        return json.loads(self.pending_file.read_text(encoding="utf-8"))

    def changes(self):
        waiting = self._waiting()
        return [] if waiting is None else self._changes(self.kept(), waiting["manifest"])

    def problems(self):
        waiting = self._waiting()
        return waiting["problems"] if waiting else []

    def review_id(self):
        waiting = self._waiting()
        return waiting["id"] if waiting else None

    def pending(self):
        """Every file waiting for Keep or Discard, plus anything that is not allowed."""
        waiting = self._waiting()
        if waiting is None:
            return []
        return waiting["files"] + [f"NOT ALLOWED: {problem}" for problem in waiting["problems"]]

    def review(self):
        """Everything the reviewer needs, exactly as stored when the folder was read."""
        waiting = self._waiting()
        if waiting is None:
            return {"id": None, "files": [], "diff": "", "confirm": [], "unshown": [], "problems": []}
        return {"id": waiting["id"], "files": waiting["files"], "diff": waiting["diff"], "confirm": waiting["confirm"],
                "unshown": [f"{item['path']} ({item['why']})" for item in waiting["confirm"]], "problems": waiting["problems"]}

    def diff(self):
        return self.review()["diff"]

    def summary(self):
        waiting = self._waiting()
        if waiting is None:
            return "no files"
        counts = {"added": 0, "changed": 0, "removed": 0}
        for _, kind in self.changes():
            counts[kind] += 1
        plus = sum(1 for line in waiting["diff"].splitlines() if line.startswith("+") and not line.startswith("+++"))
        minus = sum(1 for line in waiting["diff"].splitlines() if line.startswith("-") and not line.startswith("---"))
        names = waiting["files"]
        text = ", ".join(f"{count} {kind}" for kind, count in counts.items() if count) or "no files"
        text += " (" + ", ".join(names[:8]) + (", ..." if len(names) > 8 else "") + ")"
        text += f". {plus} lines added, {minus} removed."
        if waiting["confirm"]:
            text += f" {len(waiting['confirm'])} to confirm by name."
        if waiting["problems"]:
            text += f" {len(waiting['problems'])} not allowed."
        return text

    def save(self, prompt, review_id, confirmed=()):
        """Keep, and only what this person was shown.

        `review_id` is the id of the review on their screen. The folder is read again, and
        the result must be that same review, byte for byte. Each file that could not be shown
        line by line must be confirmed by name.
        """
        before = self._waiting()
        if before is None:
            return None
        now = self.check()
        if now is None:
            return None
        if not isinstance(review_id, str) or now["id"] != review_id or before["id"] != review_id:
            raise ChangedSinceReview("Dev is not the same as the review you were shown. Look at the change again.")
        if now["problems"]:
            raise VersionError("This change holds things that are not allowed: " + "; ".join(now["problems"][:5]) + ". Discard it.")
        need = {item["path"] for item in now["confirm"]}
        if set(confirmed or ()) != need:
            raise VersionError("Confirm each file that cannot be shown line by line, by ticking it: " + ", ".join(sorted(need)[:10]))
        entry = self._record(now["manifest"], "builder: " + " ".join(prompt.split())[:70])
        self.pending_file.unlink(missing_ok=True)
        self.collect()
        return {"version": entry["id"], "files": now["files"]}

    def discard(self):
        """Put the dev folder back exactly as the last kept version had it."""
        self._restore(self.kept())
        left = self.check()
        self.collect()
        if left is not None:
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

    def write_out(self, manifest, target):
        """Write a recorded set of files into an empty folder."""
        target = Path(target)
        for path, entry in manifest.items():
            file = target / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(self._blob(entry["sha"]))
            file.chmod(0o755 if entry["exec"] else 0o644)
        return len(manifest)

    def materialize(self, target):
        """Write the kept version into an empty folder. This, not the dev folder, is what gets promoted."""
        return self.write_out(self.kept(), target)

    def collect(self):
        """Delete stored bytes that no kept version and no waiting review still uses, so discarded changes free their space."""
        wanted = set()
        for version in self._versions():
            wanted.add(version["manifest"])
            wanted.update(entry["sha"] for entry in self._manifest(version).values())
        waiting = self._waiting()
        if waiting:
            wanted.update(entry["sha"] for entry in waiting["manifest"].values())
        if not self.blobs.is_dir():
            return
        for folder in self.blobs.iterdir():
            for blob in folder.iterdir():
                if blob.name not in wanted:
                    blob.unlink(missing_ok=True)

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
                    if name in SKIP_DIRS:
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
                    os.unlink(name, dir_fd=fd)
            except (OSError, VersionError):
                continue   # whatever could not be removed is reported by the scan that follows

    def _remove_tree(self, name, parent):
        """Remove a folder and everything in it, however deep, without following a link and
        without recursion: walk down to a folder with no folders inside, empty it, remove it, repeat."""
        for _ in range(2_000_000):
            up, here, here_name = None, os.open(name, DIR_FLAGS, dir_fd=parent), name
            try:
                while True:
                    inner_dir = None
                    for inner in os.listdir(here):
                        if stat.S_ISDIR(os.stat(inner, dir_fd=here, follow_symlinks=False).st_mode):
                            inner_dir = inner
                            break
                        os.unlink(inner, dir_fd=here)
                    if inner_dir is None:
                        break
                    child = os.open(inner_dir, DIR_FLAGS, dir_fd=here)
                    if up is not None:
                        os.close(up)
                    up, here, here_name = here, child, inner_dir
                os.rmdir(here_name, dir_fd=up if up is not None else parent)
                if up is None:
                    return
            finally:
                os.close(here)
                if up is not None:
                    os.close(up)
        raise VersionError(f"{name} holds too much to remove")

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
