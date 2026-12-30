"""Try "Install update" on a pretend install, through the real screen. Nothing goes online, except to fetch an older full
zip when that isn't in the test folder.

    python tools/update_check.py --zip FULL_ZIP        on Windows: the cases that fit what changed since the last release
    python tools/update_check.py --source              elsewhere: the same for this checkout, without the launcher

    --all            every case
    --python-only    the real update, and the cases for a newer Python
    --only TEXT      only the cases with this text in their name, such as one that failed
    --from vX.Y.Z    the release to update from and to compare with, instead of the last one
    --plan           only say which cases it would run
    --jobs 4         how many run side by side; 1 helps to find out why one fails

It always tries the real update, from the last release to this version. When the bundled Python changed, it adds the cases
for that. When the update code, launcher, startup code or update screens changed, it runs them all. See kind_of_change.

Needs Playwright (it's in the test folder that tools/release.py makes). FULL_ZIP is the full zip. It's extracted to a
temporary folder with empty data and started with the launcher on a port of its own. In that copy only, the function that
asks GitHub reads made-up releases from a folder. Every case starts from a fresh copy, and checks which version runs
and every file afterwards.
"""
import argparse
import ast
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

import release

REPO = Path(__file__).resolve().parent.parent
PORTS, PORTS_LOCK = set(), threading.Lock()  # the ports the cases use
WINDOWS = os.name == "nt"
TOP = "Portfolio Manager/"
BAT = "Portfolio Manager.bat"
NEXT = "99.0.0"
UNFINISHED = "update-unfinished.txt"
UPDATER = {BAT, "app/run.py", "app/core/updates.py", "app/core/winhttp.py", "app/core/port.py", "app/core/quit.py",
           "app/core/open_browser.py", "app/core/snapshots.py"}
SCREENS = {"_close_settings", "_release", "_install_update", "_ask_install", "_about_update"}  # the update screens in main.py
SCREEN_WORDS = ('"installing"', '"updated"', "update_ask")  # what the rest of them is known by
FOR_PYTHON = ("an update with a newer Python", "a Python that doesn't work is undone",
              "an update with a newer Python that is cut off is undone at the next start")
PRETEND = '''

def _fetch(url, kind, limit, seconds, told=lambda size: None):  # added by tools/update_check.py, in this copy only
    with open(os.path.join(%r, url.split("/")[-1].split("?")[0]), "rb") as handle:
        raw = handle.read(limit)
    slow = url.endswith(".zip") and os.path.exists(os.path.join(%r, "slow"))
    for part in range(1, 41 if slow else 5):
        told(len(raw) * part // (40 if slow else 4))
        if slow:
            time.sleep(0.25)
    if slow:
        open(os.path.join(%r, "arrived"), "w").close()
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


def update_parts(main):
    """The parts of main.py that belong to updating, as text."""
    text = main.decode("utf-8").replace("\r\n", "\n")
    parts = [line.strip() for line in text.splitlines() if "update_ask" in line]
    for part in ast.parse(text).body:
        code = ast.get_source_segment(text, part)
        if getattr(part, "name", "") in SCREENS or isinstance(part, ast.If) and any(w in code for w in SCREEN_WORDS):
            parts.append(code)
    return parts


def kind_of_change(old, new):
    """What to try, from the files of the last release and of this version: "all", "python" or "real"."""
    changed = {n for n in old.keys() | new.keys() if old.get(n, b"").replace(b"\r\n", b"\n") != new.get(n, b"").replace(b"\r\n", b"\n")}
    if changed & UPDATER or any(n.startswith("app/.streamlit/") for n in changed):
        return "all"
    if update_parts(old["app/main.py"]) != update_parts(new["app/main.py"]):
        return "all"
    return "python" if "app/PYTHON.txt" in changed else "real"


def last_release():
    """The tag of the newest release that this checkout comes after."""
    def tags(which):
        return {t for t in release.git("tag", which, "HEAD").decode().split() if re.fullmatch(r"v\d+\.\d+\.\d+", t)}
    found = tags("--merged") - tags("--points-at")
    need(found, "No earlier release found: run git fetch --tags")
    return max(found, key=lambda t: tuple(int(x) for x in t[1:].split(".")))


def full_zip_files(path):
    with zipfile.ZipFile(path) as archive:
        return {n[len(TOP):]: archive.read(n) for n in archive.namelist() if not n.endswith(("/", "data/.keep"))}


def publish(folder, files, python, damaged, version=NEXT):
    """The made-up release. The full zip is only made when the Python changes, as the app only needs it then."""
    zips = {f"Portfolio-Manager-App-Update-{version}.zip": zipped({n: c for n, c in files.items() if not n.startswith("python/")})}
    if python:
        zips[f"Portfolio-Manager-Windows-{version}.zip"] = zipped({**files, "data/.keep": b""}, TOP)
    release = {"tag_name": "v" + version, "body": "- **New:** Made up.", "published_at": "2099-01-01T00:00:00Z",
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


def case(name, files, change, version, damaged=False, hold=None, cut=False, stop=False, real=None):
    """Install the release that change makes, then compare. version is the one that must run afterwards. real has the files of
    the last release: then that updates to files, as it does for everyone. Returns how long each step took."""
    from playwright.sync_api import Error, sync_playwright
    first = real or files
    now = first["app/VERSION.txt"].split()[0].decode()
    target = version if real else NEXT
    folder = Path(tempfile.mkdtemp(prefix="pm-update-check-"))
    install, web = folder / "Portfolio Manager", folder / "web"
    port = free_port()
    windows, held, page, steps, began = [], None, None, [], time.monotonic()

    def done(step):
        nonlocal began
        steps.append(f"{step} {time.monotonic() - began:.0f}")
        began = time.monotonic()

    try:
        added = PRETEND % ((str(web),) * 3) + CUT * cut
        old = {**first, "app/core/updates.py": first["app/core/updates.py"] + added.encode()}
        if real:
            new = {**files, "app/VERSION.txt": files["app/VERSION.txt"] if version != NEXT else (NEXT + "\n2099-01-01\n").encode()}
            python = old["app/PYTHON.txt"].split() != new["app/PYTHON.txt"].split()
        else:
            old["app/dropped.py"] = b"x"
            new = {**files, "app/VERSION.txt": (NEXT + "\n2099-01-01\n").encode(), **change}
            python = any(n.startswith("python/") for n in change)
        write_files({**old, "mine.txt": b"mine", "data/mine.txt": b"mine"}, install)
        publish(web, new, python, damaged, target)
        if stop:
            (web / "slow").touch()
        done("copy")
        windows.append(launch(install, port))
        wait_for(lambda: healthy(port), 90, "The pretend install didn't start")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome" if WINDOWS else None)
            page = browser.new_page()
            try:
                page.goto(f"http://localhost:{port}")
                shown_version(page, now)
                done("start")
                data = install / "data" / "portfolio.db"
                with closing(sqlite3.connect(data)) as c:
                    c.execute("INSERT INTO settings (key, value) VALUES ('update_check', 'mine')")
                    c.commit()
                page.get_by_role("button", name=f"Portfolio Manager v{now}").first.click()
                page.get_by_role("button", name="Check for updates").click()
                page.get_by_role("button", name="Install update").click()
                go = page.get_by_role("button", name="Install", exact=True)
                if stop:
                    page.get_by_role("button", name="Cancel", exact=True).click()
                    go.wait_for(state="detached", timeout=30000)
                    page.get_by_role("button", name="Install update").click()
                if hold:
                    held = open(install / hold, "rb")  # Windows then refuses to delete it
                go.click()
                if stop:
                    page.get_by_text(f"Downloading version {NEXT}").first.wait_for(timeout=30000)
                    need(page.get_by_role("button", name="Cancel", exact=True).count() == 0, "Cancel is still there during the download")
                    page.keyboard.press("Escape")
                    page.get_by_role("dialog").wait_for(state="detached", timeout=30000)
                    page.wait_for_timeout(15000)  # longer than the rest of the download
                    need(not (web / "arrived").exists(), "The download went on after Settings was closed")
                    need(healthy(port) and windows[0].poll() is None, "The app stopped")
                elif damaged:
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
                    works, undone = page.get_by_text("is installed. What's new"), page.get_by_text("The update couldn't be installed")
                    works.or_(undone).first.wait_for(timeout=400000)
                    need(works.count() == (version == target), "The update was undone" if version == target else "The update wasn't undone")
                shown_version(page, version)
                wait_for(lambda: not (install / UNFINISHED).exists(), 20, "The mark of an unfinished update is still there")
                done("update")
                if held:
                    held.close()
                    held = None
                with closing(sqlite3.connect(data)) as c:
                    need(c.execute("SELECT value FROM settings WHERE key = 'update_check'").fetchone() == ("mine",), "The data changed")
                need((install / "data" / "mine.txt").read_bytes() == b"mine", "A file in data changed")
                want = {**(new if version == target else old), "mine.txt": b"mine"}
                have = program_files(install)
                wrong = [n for n in want.keys() | have.keys() if want.get(n) != have.get(n)]
                need(not wrong, f"{len(wrong)} files are wrong, such as {wrong[:3]}")
                backups = list((install / "backups").glob(f"portfolio-before-{target}-*.db")) if (install / "backups").exists() else []
                need(len(backups) == (0 if damaged or stop else 1), f"There are {len(backups)} backups")
                if damaged:
                    page.goto(f"http://localhost:{port}")
                page.get_by_role("button", name="Quit").click()
                wait_for(lambda: not healthy(port), 30, "The app didn't quit")
                done("compare")
            except (Failed, Error) as error:
                try:
                    seen = page.locator("body").inner_text(timeout=5000)
                except Error:
                    seen = "nothing, as the page doesn't answer"
                raise Failed(f"{error}\n  The page shows: {' | '.join(seen.split(chr(10)))[-1500:]}")
            browser.close()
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
    done("delete")
    return ", ".join(steps)


def leftovers():
    """Temporary folders that the updater made. The one of a Python update goes at the next start of the app."""
    return set(Path(tempfile.gettempdir()).glob("portfolio-manager-old-*"))


def main():
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = options.add_mutually_exclusive_group(required=True)
    source.add_argument("--zip", type=Path, help="the full zip")
    source.add_argument("--source", action="store_true", help="use this checkout and the Python that runs this")
    options.add_argument("--jobs", type=int, default=4, help="how many cases run side by side")
    options.add_argument("--only", default="", help="only the cases with this text in their name")
    options.add_argument("--from", dest="tag", help="the release to update from, instead of the last one")
    options.add_argument("--plan", action="store_true", help="only say which cases it would run")
    group = options.add_mutually_exclusive_group()
    group.add_argument("--all", action="store_true", help="every case, whatever changed")
    group.add_argument("--python-only", action="store_true", help="the real update, and the cases for a newer Python")
    chosen = options.parse_args()
    need(chosen.source or WINDOWS, "--zip needs Windows")
    if chosen.zip:
        files = full_zip_files(chosen.zip)
    else:
        paths = [p for p in (REPO / "app").rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        files = {p.relative_to(REPO).as_posix(): p.read_bytes() for p in [*paths, *(REPO / n for n in (BAT, "README.md", "CHANGELOG.md"))]}
        files["python/python.exe"] = b"stands in for Python"
    now = files["app/VERSION.txt"].split()[0].decode()
    tag = chosen.tag or last_release()
    before_files = release.commit_files(tag)
    kind = "all" if chosen.all or chosen.only else "python" if chosen.python_only else kind_of_change(before_files, files)
    why = "as asked" if chosen.all or chosen.only or chosen.python_only else {
        "all": "the update code, launcher, startup code or update screens changed", "python": "the bundled Python changed",
        "real": "nothing about updating changed"}[kind]
    # A branch keeps the last version until the build, and the app only installs a newer one
    target = now if release.version_of(before_files) != now else NEXT
    python = {"app/PYTHON.txt": b"99.0.0 made-up\n", "python/added.txt": b"x"}
    page_error = {"app/main.py": files["app/main.py"] + b"\nraise RuntimeError('made up')\n"}
    no_start = {"app/run.py": b"raise SystemExit(3)\n"}
    launcher = {BAT: files[BAT] + b"rem new\r\n", "extra/new.txt": b"x"}
    real = f"the real update from {tag[1:]} to {'this version' if target == NEXT else now}"
    cases = [(real, {}, target, {"real": before_files}),
             ("a normal update, with a new launcher and a new folder", launcher, NEXT, {}),
             ("an update with a newer Python", python, NEXT, {}),
             ("Cancel, and closing Settings during the download, install nothing", {}, now, {"stop": True}),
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
    if kind != "all":
        some = (real, *(FOR_PYTHON if kind == "python" else ()))
        cases = [c for c in cases if c[0] in some]
        need(len(cases) == (len(some) if WINDOWS or kind == "real" else 2), "A case that FOR_PYTHON names is gone")
    cases = [c for c in cases if chosen.only.lower() in c[0].lower()]
    need(cases, "No case has that text in its name")
    print(f"Compared with {tag}: {why}, so {len(cases)} cases" if len(cases) > 1 else f"Compared with {tag}: {why}, so 1 case", flush=True)
    if chosen.plan:
        print("\n".join("  " + c[0] for c in cases))
        return 0
    if any("real" in c[3] for c in cases):  # its Python is the same one, or comes from the last full zip up to that release
        source = files
        if chosen.zip and before_files["app/PYTHON.txt"].split() != files["app/PYTHON.txt"].split():
            source = full_zip_files(release.released_zip(*release.last_full(tag, NEXT)))
            need(source["app/PYTHON.txt"].split() == before_files["app/PYTHON.txt"].split(), f"The last full zip up to {tag} has another Python")
        before_files.update({n: c for n, c in source.items() if n.startswith("python/")})
    began = time.monotonic()
    before = leftovers()

    def run(one):
        name, change, version, more = one
        try:
            start = time.monotonic()
            steps = case(name, files, change, version, **more)
            print(f"OK: {name} ({time.monotonic() - start:.0f} s: {steps})", flush=True)
            return 0
        except Exception as error:  # noqa: BLE001 - the other cases go on
            print(f"FAILED: {name}: {error}\n  To run only this one: --only \"{name}\"", flush=True)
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
    except (Failed, release.Failed) as error:
        sys.exit(f"FAILED: {error}")
