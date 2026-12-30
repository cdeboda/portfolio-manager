"""Settings > About: "Check for updates" and "Install update". Both go online only when they're chosen, or at the start
when "Check when the app starts" is on. Based on Network Scanner's updater.

The app downloads the app-only zip of the newest release, checks it, backs up the data, saves the new files in a
temporary folder and stops. run.py, which started it and keeps running, then swaps the files, tries the new version on
a copy of the data and starts it in the same window. Files are written one by one and folders are never renamed, as
OneDrive marks folders read-only. If anything fails, the old files go back.

When the python folder changes too, it comes from the newest full zip. Windows won't replace a program that runs, so
the old app and Python are copied to the temporary folder, and that copy finishes the update in a window of its own.
data is never touched.

When the swap is cut off, as by a power loss, UNFINISHED stays behind. The launcher then puts the old files back.

Standard library only: run.py uses this before the app's libraries are loaded.
"""
from __future__ import annotations

import ctypes
import glob
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

from . import port as ports
from . import winhttp

PROJECT = "cdeboda/portfolio-manager"
NEWEST = f"https://api.github.com/repos/{PROJECT}/releases/latest"
RECENT = f"https://api.github.com/repos/{PROJECT}/releases?per_page=100"  # so that the last full zip is among them
# The links are made here, so an answer from GitHub can't send anyone to another website.
PAGE = "https://github.com/%s/releases/tag/v%s"
DOWNLOAD = "https://github.com/%s/releases/download/v%s/%s"
ZIPS = {"app-only": "Portfolio-Manager-App-Update-%s.zip", "full": "Portfolio-Manager-Windows-%s.zip"}
MAX_ANSWER, MAX_ZIP, MAX_FILES = 5_000_000, 200_000_000, 700_000_000
OURS = ("app", "python")  # an update makes these folders exactly like the release
CHANGES = ("- **New:**", "- **Changed:**", "- **Fixed:**")
NEVER = ("data", "backups")
NEEDED = {"app/main.py", "app/run.py", "app/VERSION.txt", "app/PYTHON.txt"}
TOP = "Portfolio Manager/"  # the folder inside the full zip
START_SECONDS = 90
UNFINISHED = "update-unfinished.txt"  # beside the launcher while files are swapped, with the name of the temporary folder
NOT_UPDATE = "The download isn't a Portfolio Manager update, so it wasn't installed."
WANTED = "portfolio-manager-update-"  # the temporary file of run.py where the app says what to install
OLD = "portfolio-manager-old-"  # temporary folders of an update: the new files, and the version that is replaced
HANDOVER = "PORTFOLIO_UPDATE"  # set by run.py: the file where the app says which temporary folder has the update
INSTALL = 42  # the app's exit code that asks run.py to install it
UNSAFE = re.compile(r'^$|[\\:*?"<>|\x00-\x1f]|[. ]$|^(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)', re.I)  # names Windows can't have


class UpdateError(Exception):
    """Something to tell the person, in plain words."""


def _parts(version: str) -> tuple:
    return tuple(int(part) for part in version.split("."))


# --- asking GitHub -------------------------------------------------------------
def _fetch(url: str, kind: str, limit: int, seconds: int, told=lambda size: None) -> bytes:
    try:
        # GitHub refuses requests without a name. The version in use isn't sent.
        return winhttp.fetch(url, {"User-Agent": "Portfolio-Manager", "Accept": kind}, limit, seconds, told)
    except winhttp.NotTrusted:
        raise UpdateError("Windows couldn't confirm that this is the real GitHub website, so nothing was downloaded. "
                          "Antivirus software or a network filter that checks secure websites can cause this. "
                          "Check the computer's date, or try another network.")
    except urllib.error.HTTPError as error:
        if error.code in (403, 429):
            raise UpdateError("GitHub isn't answering this network right now, or a network filter blocks it. Try again in an hour.")
        raise UpdateError(f"GitHub answered with error {error.code}. Try again later.")
    except (OSError, http.client.HTTPException) as error:
        raise UpdateError(f"Couldn't reach GitHub ({getattr(error, 'reason', error)}). Check the internet connection.")


def _version(release: dict) -> str:
    return re.fullmatch(r"v(\d{1,5}\.\d{1,5}\.\d{1,5})", release["tag_name"]).group(1)


def _zip(release: dict, kind: str) -> dict:
    """What GitHub says about a release's app-only or full zip."""
    name = ZIPS[kind] % _version(release)
    return next((a for a in release.get("assets") or [] if a.get("name") == name), {})


def _sha(release: dict, kind: str) -> str:
    """The zip's SHA-256, or "" when it has none."""
    found = re.fullmatch(r"sha256:([0-9a-f]{64})", str(_zip(release, kind).get("digest") or ""))
    return found.group(1) if found else ""


def _size(release: dict, kind: str) -> int:
    """The zip's size, only for the progress bar, or 0."""
    size = _zip(release, kind).get("size")
    return size if isinstance(size, int) and size > 0 else 0


def _ask(url: str, use):
    """use(GitHub's answer), with one message for an answer that makes no sense."""
    raw = _fetch(url, "application/vnd.github+json", MAX_ANSWER, 20)
    try:
        return use(json.loads(raw))
    except (ValueError, LookupError, TypeError, AttributeError):
        raise UpdateError("GitHub's answer couldn't be read. Try again later.")


def cant_install(root: str) -> str:
    """Why an update can't be installed from the app here, or ""."""
    if os.path.exists(os.path.join(root, ".git")):
        return "This folder is a Git copy of the source, so update it with Git."
    if not os.environ.get(HANDOVER):
        return "The app wasn't started with Portfolio Manager.bat. Quit, open it with that file, and try again."
    return ""


def check(root: str, version: str) -> dict:
    """The newest release, whether it's newer than this version, and what changed since. Nothing is downloaded or changed."""
    def describe(releases: list) -> dict:
        found = sorted(((_parts(_version(r)), r) for r in releases if not r.get("prerelease") and not r.get("draft")),
                       key=lambda pair: pair[0], reverse=True)
        release, newest = found[0][1], _version(found[0][1])
        newer = [r for parts, r in found if parts > _parts(version)]
        # Only the list of changes. A release also says things for people who read it on GitHub.
        notes = {_version(r): "\n".join(x for x in str(r.get("body") or "").splitlines() if x.startswith(CHANGES)) for r in newer}
        why = cant_install(root) or ("" if _sha(release, "app-only") else "This release has no zip that the app can install.")
        return {"newest": newest, "newer": bool(newer), "date": str(release.get("published_at") or "")[:10],
                "notes": "\n".join("#### %s\n%s" % item for item in notes.items()) if len(notes) > 1 else notes.get(newest, ""),
                "versions": len(notes), "page": PAGE % (PROJECT, newest), "why_not": why}

    return _ask(RECENT, describe)


_at_start: dict = {}  # the check when the app starts: its thread, and what it found


def check_at_start(root: str, version: str) -> None:
    """Check once, without holding up the page. Without internet nothing is said, as nobody asked."""
    def run() -> None:
        try:
            _at_start["found"] = check(root, version)
        except UpdateError:
            pass

    if "thread" not in _at_start:
        _at_start["thread"] = threading.Thread(target=run, daemon=True)
        _at_start["thread"].start()


def checking() -> bool:
    return "thread" in _at_start and _at_start["thread"].is_alive()


def found() -> dict | None:
    return _at_start.get("found")


def _quiet(text: str, share: float) -> None:
    """For when nobody watches the progress. share goes from 0 to 1."""


def _get_zip(version: str, kind: str, sha: str, size: int, told) -> dict[str, bytes]:
    """The files of a release's zip, after checking it."""
    # Only the first download says whether there's a second one
    text = "Download 2 of 2, a newer Python" if kind == "full" else f"Downloading version {version}"
    unit, letters = (1e6, "MB") if size >= 1e6 else (1e3, "KB")

    def arrived(done: int) -> None:
        got = min(done, size)
        told(text + (f": {got / unit:.0f} of {size / unit:.0f} {letters} ({got * 100 // size}%)" if size else ""), got / size if size else 0)

    arrived(0)
    raw = _fetch(DOWNLOAD % (PROJECT, version, ZIPS[kind] % version), "application/octet-stream", MAX_ZIP, 60, arrived)
    told("Checking the download", 1)
    if hashlib.sha256(raw).hexdigest() != sha:
        raise UpdateError("The download is incomplete or was changed on the way, so it wasn't installed. Try again.")
    files = unpack(raw, TOP if kind == "full" else "")
    if files["app/VERSION.txt"].split()[:1] != [version.encode()]:
        raise UpdateError(f"The download isn't version {version}, so it wasn't installed.")
    return files


def download(root: str, version: str, wanted: str, told=_quiet) -> dict[str, bytes]:
    """{path: content} of the release that was shown, after checking it. python is in it only when it changed.
    told(text, share) is called as it goes on."""
    if cant_install(root):
        raise UpdateError(cant_install(root))
    newest, sha, size = _ask(NEWEST, lambda release: (_version(release), _sha(release, "app-only"), _size(release, "app-only")))
    if newest != wanted or _parts(newest) <= _parts(version):
        raise UpdateError("The newest release has changed. Choose Check for updates again.")
    if not sha:
        raise UpdateError("This release can't be installed from here. Use the download page.")
    files = _get_zip(newest, "app-only", sha, size, told)
    if any(n.startswith("python/") for n in files):
        raise UpdateError(NOT_UPDATE)
    mark = files["app/PYTHON.txt"].split()
    if mark != _read(os.path.join(root, "app", "PYTHON.txt")).split():
        # A release without a full zip uses the same Python as the last one that has it.
        full = _ask(RECENT, lambda releases: max(((_parts(_version(r)), _version(r), _sha(r, "full"), _size(r, "full")) for r in releases
                                                 if _sha(r, "full") and _parts(_version(r)) <= _parts(newest)), default=None))
        parts = _get_zip(full[1], "full", *full[2:], told) if full else {"app/PYTHON.txt": b""}
        if parts["app/PYTHON.txt"].split() != mark or "python/python.exe" not in parts:
            raise UpdateError(f"Version {newest} needs a newer Python that isn't in the release. Nothing was changed.")
        files.update({n: c for n, c in parts.items() if n.startswith("python/")})
    return files


def unpack(raw: bytes, top: str) -> dict[str, bytes]:
    """The files in the zip, all inside the folder top. data and backups can't be in it (the full zip has an empty data)."""
    bad = UpdateError(NOT_UPDATE)
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            listed = [e for e in archive.infolist() if not e.is_dir() and e.filename != top + "data/.keep"]
            entries = {e.filename[len(top):]: e for e in listed if e.filename.startswith(top)}
            if len({n.lower() for n in entries}) != len(listed) or sum(e.file_size for e in entries.values()) > MAX_FILES:
                raise bad
            for name in entries:
                parts = name.split("/")
                first = parts[0].lower()
                if any(UNSAFE.search(p) for p in parts) or first in NEVER or first[0] == "." \
                        or first in OURS and (parts[0] != first or len(parts) < 2):
                    raise bad
            if not NEEDED <= set(entries):
                raise bad
            return {n: archive.read(e) for n, e in entries.items()}
    except UpdateError:
        raise
    except Exception:  # damaged in any of many ways
        raise bad


def hand_over(files: dict[str, bytes], told=_quiet) -> None:
    """Save the update where run.py finds it. The app must stop after this, with INSTALL as its exit code."""
    work, saved = "", []

    def one() -> None:
        saved.append(1)
        told(f"Preparing the update: {len(saved) * 100 // len(files)}%", len(saved) / len(files))

    try:
        work = tempfile.mkdtemp(prefix=OLD, dir=_temp())
        _write(files, os.path.join(work, "new"), one)
        with open(os.environ[HANDOVER], "w", encoding="utf-8") as handle:
            handle.write(work)
    except OSError as error:
        if work:
            shutil.rmtree(work, ignore_errors=True)
        raise UpdateError(f"Couldn't save the update in the temporary folder ({error.strerror or error}). Nothing was changed.")
    except BaseException:  # the page was closed or used meanwhile, so it stops here
        shutil.rmtree(work, ignore_errors=True)
        raise


# --- swapping the files, in run.py, after the app has stopped ------------------------------
class _Bar:
    """A line of text in the black window, and a bar under it that moves with every call. Showing it never stops an update."""
    def __init__(self, text: str, total: int):
        self.total, self.done, self.shown = max(total, 1), 0, -1
        self._print(text + "\n")

    def __call__(self) -> None:
        self.done = min(self.done + 1, self.total)
        percent = self.done * 100 // self.total
        if percent != self.shown:
            self.shown = percent
            try:
                live = sys.stdout.isatty()  # in a file it would be a hundred lines
            except (AttributeError, ValueError):
                live = False
            if live:
                self._print("\r  [%s] %3d%%" % (("#" * (percent * 40 // 100)).ljust(40, "."), percent) + "\n" * (percent == 100))

    @staticmethod
    def _print(text: str) -> None:
        try:
            print(text, end="", flush=True)
        except (OSError, ValueError, AttributeError):
            pass


def _no_bar() -> None:
    pass


def _patiently(work, path):
    """Do work(path). A read-only file is made writable, and one held by a virus scanner or OneDrive gets a moment."""
    for wait in (0.1, 0.3, 0.6, 1, 2, 0):
        try:
            return work(path)
        except FileNotFoundError:
            raise
        except PermissionError:
            if not wait:
                raise
            if os.path.isfile(path):
                try:
                    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
                except OSError:
                    pass
            time.sleep(wait)


def _read(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def _path(root: str, name: str) -> str:
    return os.path.join(root, *name.split("/"))


def _replaced(root: str, files) -> set[str]:
    """The files here that an update replaces: whole folders of ours, and single files anywhere else."""
    names = {n for n in files if n.split("/")[0] not in OURS and os.path.isfile(_path(root, n))}
    for ours in {n.split("/")[0] for n in files} & set(OURS):
        for folder, folders, found in os.walk(os.path.join(root, ours)):
            if ours == "app":  # python comes with its precompiled files
                folders[:] = [f for f in folders if f != "__pycache__"]
            names.update(os.path.relpath(os.path.join(folder, n), root).replace(os.sep, "/") for n in found)
    return names


def _installed(root: str, files, one=_no_bar) -> dict[str, bytes]:
    """{path: content} of _replaced()."""
    found = {}
    for name in _replaced(root, files):
        found[name] = _patiently(_read, _path(root, name))
        one()
    return found


def _write(files: dict[str, bytes], root: str, one=_no_bar) -> None:
    for name, content in files.items():
        path = _path(root, name)

        def save(target, content=content):
            with open(target, "wb") as handle:
                handle.write(content)

        os.makedirs(os.path.dirname(path), exist_ok=True)
        _patiently(save, path)
        one()


def _put(files: dict[str, bytes], root: str, remove=(), text: str = "") -> None:
    """Write the files, and make the folders of ours that they are in exactly like them. The text is shown with a bar."""
    one = _Bar(text, len(_replaced(root, files)) + 2 * len(files)) if text else _no_bar
    now = _installed(root, files, one)
    changed = {n: c for n, c in files.items() if now.get(n) != c}
    for _ in range(len(files) - len(changed)):
        one()
    _write(changed, root, one)
    for name in (now.keys() - files.keys()) | {n for n in remove if os.path.isfile(_path(root, n))}:
        _patiently(os.remove, _path(root, name))
    if _installed(root, files, one) != files:
        raise OSError("the files in the folder don't match the update")


def _tree(folder: str) -> dict[str, bytes]:
    return {os.path.relpath(os.path.join(place, n), folder).replace(os.sep, "/"): _read(os.path.join(place, n))
            for place, _, names in os.walk(folder) for n in names}


def _python(root: str) -> str:
    """The Python in this folder. Outside Windows there is none, and the one in use does."""
    path = os.path.join(root, "python", "python.exe")
    return path if os.name == "nt" and os.path.exists(path) else sys.executable


def _command(root: str, *arguments: str) -> list[str]:
    return [_python(root), "-X", "utf8", os.path.join(root, "app", "run.py"), *arguments]


def _stop(process: subprocess.Popen) -> None:
    """Stop a run.py that was started here, and the app it started."""
    if process.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        else:
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


# Shows main.py once, as a browser would, and prints its errors
SHOW_ONCE = """
import json, sys
from streamlit.testing.v1 import AppTest
at = AppTest.from_file(sys.argv[1], default_timeout=90)
at.run()
print("RESULT" + json.dumps([e.message for e in at.exception]))
"""


def _try_page(root: str, work: str) -> None:
    """Show the new version's page once on a copy of the data. The server also starts when the page has an error."""
    folder = os.path.join(work, "check", "data")
    os.makedirs(folder, exist_ok=True)
    try:
        data, copy = os.environ.get("PORTFOLIO_DB", ""), os.path.join(folder, "portfolio.db")
        if os.path.isfile(data):
            source, target = sqlite3.connect(data), sqlite3.connect(copy)
            try:
                source.backup(target)
                # It stays offline, and only uses its own folder
                target.execute("DELETE FROM settings WHERE key IN ('backup_folder', 'watch_folder')")
                target.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, '0')",
                                   [("use_internet",), ("auto_backup",), ("check_updates",)])
                target.commit()
            finally:
                source.close()
                target.close()
        try:
            shown = subprocess.run([_python(root), "-X", "utf8", "-c", SHOW_ONCE, os.path.join(root, "app", "main.py")],
                                   cwd=os.path.join(root, "app"), env={**os.environ, "PORTFOLIO_DB": copy}, timeout=180,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            raise OSError("the new version took too long to open")
        found = re.search(r"^RESULT(.*)$", shown.stdout, re.M)
        if not found or json.loads(found[1]):
            raise OSError("the new version shows an error" + (f" ({json.loads(found[1])[0][:200]})" if found else ""))
    finally:
        shutil.rmtree(os.path.join(work, "check"), ignore_errors=True)


def _start(root: str, port: int) -> tuple[subprocess.Popen, bool]:
    """Start the app that is in the folder now, in this window. Its process, and whether it answers."""
    end = time.time() + 20
    while not ports.is_free(port):  # so that the answer below can't come from another program
        if time.time() > end:
            raise OSError(f"another program is using port {port}")
        time.sleep(0.3)
    process = subprocess.Popen(_command(root, "--no-browser", f"--port={port}"), cwd=root, start_new_session=os.name != "nt")
    end = time.time() + START_SECONDS
    while time.time() < end and process.poll() is None:
        if ports.answers(port):
            return process, True
        time.sleep(0.3)
    _stop(process)
    return process, False


def _temp() -> str:
    """Where the launcher looks too."""
    folder = os.environ.get("TEMP", "")
    return folder if os.name == "nt" and os.path.isdir(folder) else tempfile.gettempdir()


def clean() -> None:
    """Delete temporary folders of finished updates, and very old ones. One whose Python still runs stays. The small file of
    a run.py that was force-closed goes too."""
    for path in glob.glob(os.path.join(glob.escape(_temp()), WANTED + "*")):
        try:
            if time.time() - os.path.getmtime(path) > 14 * 86400:
                os.remove(path)
        except OSError:
            pass
    for folder in glob.glob(os.path.join(glob.escape(_temp()), OLD + "*")):
        try:
            finished = os.path.exists(os.path.join(folder, "done")) or time.time() - os.path.getmtime(folder) > 14 * 86400
        except OSError:
            continue
        if not finished:
            continue
        try:
            os.remove(os.path.join(folder, "old", "python", "python.exe"))  # refused while it runs
        except FileNotFoundError:
            pass
        except OSError:
            continue
        for part in ("check", "new", "old"):
            shutil.rmtree(os.path.join(folder, part), ignore_errors=True)
            if os.path.exists(os.path.join(folder, part)):
                break  # "done" stays, so the next start tries again
        else:
            shutil.rmtree(folder, ignore_errors=True)


def _named(files: dict[str, bytes]) -> str:
    return files["app/VERSION.txt"].split()[0].decode()


def install(root: str, work: str, port: int) -> int:
    """Install the update that hand_over() saved in the work folder, and start the new version. The app must have stopped.

    Returns when the app that was started stops, or when another window has taken over.
    """
    signal.signal(signal.SIGINT, lambda *_: None)  # Ctrl+C can't stop this halfway. The app started below still gets it
    version = _named({"app/VERSION.txt": _read(os.path.join(work, "new", "app", "VERSION.txt"))})
    print(f"\nInstalling version {version}. Keep this window open.", flush=True)
    files = _tree(os.path.join(work, "new"))
    try:
        one = _Bar("Step 1 of 4: saving a copy of the version you have", 2 * len(_replaced(root, files)))
        old = _installed(root, files, one)
        _write(old, os.path.join(work, "old"), one)  # on disk too, in case this is interrupted
        if any(n.startswith("python/") for n in files):
            _other_window(root, work, port)
            print("This version has a newer Python. Another window finishes the update, and this one closes.", flush=True)
            return 0
    except Exception as error:  # noqa: BLE001 - whatever it was, the app must come back
        return _go_back(root, files, None, work, port, error)
    return _swap(root, files, old, work, port)


def _other_window(root: str, work: str, port: int) -> None:
    """Start the copy of the old version in the work folder. It waits until this Python has stopped, then runs finish()."""
    _write({"plan.json": json.dumps({"root": root, "port": port}).encode()}, work)
    process = subprocess.Popen(_command(os.path.join(work, "old"), "--finish-update"), cwd=work,
                               creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0), start_new_session=os.name != "nt")
    end = time.time() + 60
    while not os.path.exists(os.path.join(work, "ready")):
        if process.poll() is not None or time.time() > end:
            _stop(process)
            raise OSError("the window that finishes the update didn't open")
        time.sleep(0.1)


def finish(copy: str) -> int:
    """Finish an update of the python folder. Runs from the copy of the old version, in a window of its own."""
    signal.signal(signal.SIGINT, lambda *_: None)
    work = os.path.dirname(copy)
    plan = json.loads(_read(os.path.join(work, "plan.json")))
    root, port = plan["root"], plan["port"]
    files, old = _tree(os.path.join(work, "new")), _tree(copy)
    if os.name == "nt":
        ctypes.windll.kernel32.SetConsoleTitleW("Portfolio Manager")
    print(f"Installing version {_named(files)} with a newer Python. This can take a few minutes. Keep this window open.", flush=True)
    _write({"ready": b""}, work)
    try:
        _wait_until_free(os.path.join(root, "python", "python.exe"))
    except OSError:
        code = _go_back(root, files, None, work, port, OSError("the old Python is still in use"))
    else:
        code = _swap(root, files, old, work, port)
    if code:
        try:
            input("\nPress Enter to close this window.")
        except EOFError:
            pass
    return code


def _wait_until_free(path: str) -> None:
    """Windows refuses to open a program for writing while it runs."""
    end = time.time() + 60
    while os.path.exists(path):
        try:
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
            with open(path, "r+b"):
                return
        except OSError:
            if time.time() > end:
                raise
            time.sleep(0.2)


_held = []  # the open file that says this update is running


def _swap(root: str, files, old, work: str, port: int) -> int:
    """Put the files in place and start the new version. If either fails, the old version goes back."""
    try:
        # Windows can't delete a file that is open, so the launcher sees that an update is running.
        _held.append(open(os.path.join(work, "busy"), "wb"))
        _write({UNFINISHED: os.path.basename(work).encode()}, root)
        _put(files, root, text="Step 2 of 4: copying the new files")
        print("Step 3 of 4: trying the new version on a copy of your data", flush=True)
        _try_page(root, work)
        print("Step 4 of 4: starting the new version", flush=True)
        process, answers = _start(root, port)
        if not answers:
            raise OSError("the new version didn't start")
    except Exception as error:  # noqa: BLE001 - whatever it was, the old version goes back
        return _go_back(root, files, old, work, port, error)
    print(f"Version {_named(files)} is installed.", flush=True)
    return _stay(root, process, work)


def _go_back(root: str, files, old, work: str, port: int, error: Exception) -> int:
    """Put the old files back, if any were replaced, and start the old version."""
    print(f"\nVersion {_named(files)} couldn't be installed: {error}.", flush=True)
    if old is not None:
        try:
            _put(old, root, files.keys() - old.keys(), "Putting the old files back")
        except Exception as problem:  # noqa: BLE001
            print(f"The old version couldn't be put back either: {problem}.\nIts files are in {os.path.join(work, 'old')}\n"
                  "Your data wasn't changed. Start Portfolio Manager again to try once more.", flush=True)
            return 1
    print("The version you had is still installed. Starting it again.", flush=True)
    try:
        process, _ = _start(root, port)
    except OSError as problem:
        print(f"It couldn't start: {problem}. Your data wasn't changed. Start Portfolio Manager again.", flush=True)
        _tidy(root, work)
        return 1
    return _stay(root, process, work)


def _tidy(root: str, work: str) -> None:
    if _held:
        try:
            _patiently(os.remove, os.path.join(root, UNFINISHED))
        except OSError:
            pass  # the launcher then puts the old version back at the next start
        _held.pop().close()
    if os.path.exists(os.path.join(work, "plan.json")):
        _write({"done": b""}, work)  # this Python may run from there, so a later start deletes it
    else:
        shutil.rmtree(work, ignore_errors=True)


def _stay(root: str, process: subprocess.Popen, work: str) -> int:
    """Clean up, and keep this window until the app that runs in it stops."""
    _tidy(root, work)
    return process.wait()
