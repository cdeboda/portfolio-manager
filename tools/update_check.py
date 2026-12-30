"""Try "Install update" on a pretend install, through the real screen. Nothing goes online.

    python tools/update_check.py --zip FULL_ZIP [--jobs 3] [--only TEXT]      on Windows: every case
    python tools/update_check.py --zip FULL_ZIP --python-only                 on Windows: when only the bundled Python changed
    python tools/update_check.py --source [--jobs 3]                          elsewhere: this checkout, without the launcher

Needs Playwright (it's in the test folder that tools/release.py makes). FULL_ZIP is the full zip. It's extracted to a
temporary folder with empty data and started with the launcher on a port of its own. In that copy only, the function that
asks GitHub reads made-up releases from a folder. Every case starts from a fresh copy, and checks which version runs
and every file afterwards. Several run side by side; --jobs 1 helps to find out why one fails.
"""
import argparse
import concurrent.futures
import hashlib
import io
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from contextlib import closing
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parent.parent
PORTS, PORTS_LOCK = set(), threading.Lock()  # the ports the cases use
WINDOWS = os.name == "nt"
TOP = "Portfolio Manager/"
BAT = "Portfolio Manager.bat"
NEXT = "99.0.0"
UNFINISHED = "update-unfinished.txt"
PRETEND = '''

def _fetch(url, kind, limit, seconds, told=lambda size: None):  # added by tools/update_check.py, in this copy only
    with open(os.path.join(%r, url.split("/")[-1].split("?")[0]), "rb") as handle:
        raw = handle.read(limit)
    for part in range(1, 5):
        told(len(raw) * part // 4)
    return raw
'''
CUT = '''

_whole = _put


def _put(files, root, remove=(), text=""):  # added by tools/update_check.py: stops halfway, like a power loss
    if files["app/VERSION.txt"].startswith(b"99."):
        _write(dict(list(files.items())[::2]), root)
        os._exit(9)
    _whole(files, root, remove, text)
'''


class Failed(Exception):
    pass


def need(ok, message):
    if not ok:
        raise Failed(message)


def wait_for(find, seconds, message):
    end = time.time() + seconds
    while time.time() < end:
        found = find()
        if found:
            return found
        time.sleep(0.3)
    raise Failed(message)


def write_files(files, folder):
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def program_files(install):
    """Everything in the install except data, backups and what Python writes for itself in app."""
    found = {p.relative_to(install).as_posix(): p for p in install.rglob("*") if p.is_file()}
    return {n: p.read_bytes() for n, p in found.items()
            if not n.startswith(("data/", "backups/")) and not (n.startswith("app/") and "__pycache__" in n)}


def zipped(files, top=""):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for name, content in files.items():
            archive.writestr(top + name, content)
    return out.getvalue()


def publish(folder, files, python, damaged):
    """The made-up release. The full zip is only made when the Python changes, as the app only needs it then."""
    zips = {f"Portfolio-Manager-App-Update-{NEXT}.zip": zipped({n: c for n, c in files.items() if not n.startswith("python/")})}
    if python:
        zips[f"Portfolio-Manager-Windows-{NEXT}.zip"] = zipped({**files, "data/.keep": b""}, TOP)
    release = {"tag_name": "v" + NEXT, "body": "- **New:** Made up.", "published_at": "2099-01-01T00:00:00Z",
               "assets": [{"name": n, "size": len(z), "digest": "sha256:" + hashlib.sha256(z).hexdigest()} for n, z in zips.items()]}
    if damaged:
        zips = {n: z[:-100] for n, z in zips.items()}
    write_files({"latest": json.dumps(release).encode(), "releases": json.dumps([release]).encode(), **zips}, folder)


def healthy(port):
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(f"http://127.0.0.1:{port}/_stcore/health", timeout=2).read() == b"ok"
    except OSError:
        return False


def launch(install, port):
    """The launcher sets where the data is. Elsewhere this does the same."""
    options = ["--no-browser", f"--port={port}"]
    env = {k: v for k, v in os.environ.items() if k not in ("PORTFOLIO_DB", "PORTFOLIO_UPDATE")}
    if WINDOWS:
        return subprocess.Popen([str(install / BAT), *options], cwd=install, env=env, creationflags=subprocess.CREATE_NEW_CONSOLE)
    env.update(PORTFOLIO_DB=str(install / "data" / "portfolio.db"), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.Popen([sys.executable, str(install / "app" / "run.py"), *options], cwd=install, env=env, start_new_session=True,
                            stdout=open(install.parent / "window.log", "ab"), stderr=subprocess.STDOUT)


def end(window):
    """Stop a launcher that was started here, and what it started."""
    if WINDOWS:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(window.pid)], capture_output=True)
    elif window.poll() is None:
        os.killpg(window.pid, signal.SIGKILL)
        window.wait()


def cut_off(install):
    """Whether the updater stopped halfway: its mark is there, and it no longer holds its file open."""
    mark = install / UNFINISHED
    if not mark.exists():
        return False
    try:
        (Path(tempfile.gettempdir()) / mark.read_text() / "busy").unlink(missing_ok=True)
        return True
    except OSError:
        return False


def shown_version(page, version):
    page.get_by_role("button", name=f"Portfolio Manager v{version}").first.wait_for(timeout=60000)


def free_port():
    """A free port that no other case has: they run side by side, and Windows or Linux can hand out the same one twice."""
    with PORTS_LOCK:
        while True:
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            if port not in PORTS:
                PORTS.add(port)
                return port


def case(name, files, change, version, damaged=False, hold=None, cut=False):
    """Install the release that change() makes, then compare. version is the one that must run afterwards."""
    now = files["app/VERSION.txt"].split()[0].decode()
    folder = Path(tempfile.mkdtemp(prefix="pm-update-check-"))
    install, web = folder / "Portfolio Manager", folder / "web"
    port = free_port()
    windows, held = [], None
    try:
        old = {**files, "app/core/updates.py": files["app/core/updates.py"] + (PRETEND % str(web) + CUT * cut).encode(), "app/dropped.py": b"x"}
        new = {**files, "app/VERSION.txt": (NEXT + "\n2099-01-01\n").encode(), **change}
        write_files({**old, "mine.txt": b"mine", "data/mine.txt": b"mine"}, install)
        publish(web, new, any(n.startswith("python/") for n in change), damaged)
        windows.append(launch(install, port))
        wait_for(lambda: healthy(port), 90, "The pretend install didn't start")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome" if WINDOWS else None)
            page = browser.new_page()
            page.goto(f"http://localhost:{port}")
            shown_version(page, now)
            data = install / "data" / "portfolio.db"
            with closing(sqlite3.connect(data)) as c:
                c.execute("INSERT INTO settings (key, value) VALUES ('update_check', 'mine')")
                c.commit()
            page.get_by_role("button", name=f"Portfolio Manager v{now}").first.click()
            page.get_by_role("button", name="Check for updates").click()
            page.get_by_role("button", name="Install update").click()
            if hold:
                held = open(install / hold, "rb")  # Windows then refuses to delete it
            page.get_by_role("button", name="Install", exact=True).click()
            if damaged:
                page.get_by_text("The download is incomplete").wait_for(timeout=60000)
            elif cut:
                wait_for(lambda: cut_off(install), 180, "The update wasn't cut off")
                end(windows[0])  # it waits for a key, as after a real error
                need(program_files(install) != {**old, "mine.txt": b"mine"}, "Nothing was replaced before the cut")
                windows.append(launch(install, port))
                wait_for(lambda: healthy(port), 240, "The app didn't start again")
                page.wait_for_timeout(5000)  # the open page reloads itself first
                page.goto(f"http://localhost:{port}")
            else:  # the page comes back by itself
                page.get_by_text("is installed. What's new" if version == NEXT else "The update couldn't be installed").wait_for(timeout=400000)
            shown_version(page, version)
            wait_for(lambda: not (install / UNFINISHED).exists(), 20, "The mark of an unfinished update is still there")
            if held:
                held.close()
                held = None
            with closing(sqlite3.connect(data)) as c:
                need(c.execute("SELECT value FROM settings WHERE key = 'update_check'").fetchone() == ("mine",), "The data changed")
            want = {**(new if version == NEXT else old), "mine.txt": b"mine"}
            have = program_files(install)
            wrong = [n for n in want.keys() | have.keys() if want.get(n) != have.get(n)]
            need(not wrong, f"{len(wrong)} files are wrong, such as {wrong[:3]}")
            backups = list((install / "backups").glob(f"portfolio-before-{NEXT}-*.db")) if (install / "backups").exists() else []
            need(len(backups) == (0 if damaged else 1), f"There are {len(backups)} backups")
            if damaged:
                page.goto(f"http://localhost:{port}")
            page.get_by_role("button", name="Quit").click()
            wait_for(lambda: not healthy(port), 30, "The app didn't quit")
            browser.close()
        print(f"OK: {name}", flush=True)
    finally:
        if held:
            held.close()
        for window in windows:
            end(window)
        for _ in range(20):  # Windows holds the files of a program that just stopped for a moment
            shutil.rmtree(folder, ignore_errors=True)
            if not folder.exists():
                break
            time.sleep(0.5)


def leftovers():
    """Temporary folders that the updater made. The one of a Python update goes at the next start of the app."""
    return set(Path(tempfile.gettempdir()).glob("portfolio-manager-old-*"))


def main():
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = options.add_mutually_exclusive_group(required=True)
    source.add_argument("--zip", type=Path, help="the full zip")
    source.add_argument("--source", action="store_true", help="use this checkout and the Python that runs this")
    options.add_argument("--jobs", type=int, default=3, help="how many cases run side by side")
    options.add_argument("--only", default="", help="only the cases with this text in their name")
    options.add_argument("--python-only", action="store_true", help="only the cases that matter when the bundled Python changed, "
                         "and the update code, launcher and startup code didn't")
    chosen = options.parse_args()
    need(chosen.source or WINDOWS, "--zip needs Windows")
    if chosen.zip:
        with zipfile.ZipFile(chosen.zip) as archive:
            files = {n[len(TOP):]: archive.read(n) for n in archive.namelist() if not n.endswith(("/", "data/.keep"))}
    else:
        paths = [p for p in (REPO / "app").rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        files = {p.relative_to(REPO).as_posix(): p.read_bytes() for p in [*paths, *(REPO / n for n in (BAT, "README.md", "CHANGELOG.md"))]}
        files["python/python.exe"] = b"stands in for Python"
    now = files["app/VERSION.txt"].split()[0].decode()
    python = {"app/PYTHON.txt": b"99.0.0 made-up\n", "python/added.txt": b"x"}
    page_error = {"app/main.py": files["app/main.py"] + b"\nraise RuntimeError('made up')\n"}
    no_start = {"app/run.py": b"raise SystemExit(3)\n"}
    launcher = {BAT: files[BAT] + b"rem new\r\n", "extra/new.txt": b"x"}
    cases = [("a normal update, with a new launcher and a new folder", launcher, NEXT, {}),
             ("an update with a newer Python", python, NEXT, {}),
             ("a damaged download changes nothing", {}, now, {"damaged": True}),
             ("a version whose page shows an error is undone", page_error, now, {}),
             ("a version that doesn't start is undone", no_start, now, {}),
             ("a version with a newer Python that doesn't start is undone", {**python, **no_start}, now, {})]
    if WINDOWS:
        cases += [("a Python that doesn't work is undone", {**python, "python/python.exe": b"not a program"}, now, {}),
                  ("a file that can't be deleted undoes the update", {}, now, {"hold": "app/dropped.py"}),
                  ("a file that can't be deleted undoes the update with a newer Python", python, now, {"hold": "app/dropped.py"}),
                  ("an update that is cut off is undone at the next start", {}, now, {"cut": True}),
                  ("an update with a newer Python that is cut off is undone at the next start", python, now, {"cut": True})]
    if chosen.python_only:
        some = ("a normal update, with a new launcher and a new folder", "an update with a newer Python", "a Python that doesn't work is undone",
                "an update with a newer Python that is cut off is undone at the next start")
        cases = [c for c in cases if c[0] in some]
        need(len(cases) == (4 if WINDOWS else 2), "A case that --python-only names is gone")
    cases = [c for c in cases if re.search(re.escape(chosen.only), c[0])]
    began = time.monotonic()
    before = leftovers()

    def run(one):
        name, change, version, more = one
        try:
            case(name, files, change, version, **more)
            return 0
        except Exception as error:  # noqa: BLE001 - the other cases go on
            print(f"FAILED: {name}: {error}", flush=True)
            return 1

    with concurrent.futures.ThreadPoolExecutor(chosen.jobs) as pool:
        failed = sum(pool.map(run, cases))
    left = [p for p in leftovers() - before if not (p / "done").exists()]
    need(not left, f"{len(left)} temporary folders were left without a mark to delete them")
    for p in leftovers() - before:
        shutil.rmtree(p, ignore_errors=True)
    print(f"{len(cases) - failed} of {len(cases)} cases passed, with {len(files)} program files compared each time, in {time.monotonic() - began:.0f} s")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Failed as error:
        sys.exit(f"FAILED: {error}")
