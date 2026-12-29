"""Test, package and install a release on Windows. Standard library only; needs git, gh and Python 3.13.

    py -3.13 tools/release.py setup                      make the test folder (once, or when a requirement changes)
    py -3.13 tools/release.py test                       unit tests and pyflakes on this checkout
    py -3.13 tools/release.py start-check --install DIR  start this commit's app on a copy of the data
    py -3.13 tools/release.py zips        --install DIR  build and check both zips
    py -3.13 tools/release.py install     --install DIR  back up the data, install, check, undo if anything fails

DIR is the installed "Portfolio Manager" folder. Files always come from a commit (--commit, default HEAD), never
from the working folder, so line endings match git exactly. Merging, tagging and publishing are done by hand:
  start-check and zips, then merge, tag and publish, then install.

The test folder is Claude\\portfolio-manager-build in the user's home folder: the test tools and the latest full zip.
Copies of the data are made in its tmp folder and deleted at the end of each command.
"""
import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from copy import copy
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOME = Path.home() / "Claude" / "portfolio-manager-build"
ZIPS = HOME / "zips"
VENV_PYTHON = HOME / "venv" / "Scripts" / "python.exe"
TOP = "Portfolio Manager/"  # the folder inside the full zip
TOP_FILES = ["CHANGELOG.md", "README.md", "Portfolio Manager.bat"]
APP_PORT = 8765
KEEP_BACKUPS = 5
FIRST_SELF_UPDATE = "v1.15.0"


class Failed(Exception):
    pass


def need(ok, message: str) -> None:
    if not ok:
        raise Failed(message)


def git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, check=True).stdout


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


# ---- what's in the commit ----
def commit_files(commit: str) -> dict[str, bytes]:
    """The app and the top-level files of a commit: {path: exact content}."""
    names = git("ls-tree", "-r", "-z", "--name-only", commit, "--", "app", *TOP_FILES).decode().split("\0")
    return {n: git("cat-file", "blob", f"{commit}:{n}") for n in names if n}


def version_of(files: dict[str, bytes]) -> str:
    return files["app/VERSION.txt"].decode().split()[0]


def python_mark(build: bytes, requirements: bytes) -> str:
    """What app/PYTHON.txt must say: the Python version, and a mark of everything that decides what's in python\\. The app
    compares it before an update, to know whether python\\ has to be replaced too."""
    content = b"\n".join(x.replace(b"\r\n", b"\n") for x in (build, requirements))
    version = re.search(rb'^PY_VERSION="([\d.]+)"', build, re.M)[1].decode()
    return f"{version} {hashlib.sha256(content).hexdigest()[:12]}"


def last_full(commit: str, version: str) -> tuple[str, str]:
    """(tag, sha256) of the newest release before `version`, in the commit's history, that has a full zip. Patch releases
    only have the app-only zip."""
    def key(t: str) -> tuple:
        return tuple(int(x) for x in t[1:].split("."))
    tags = [t for t in git("tag", "--merged", commit).decode().split() if re.fullmatch(r"v\d+\.\d+\.\d+", t)]
    for t in sorted((t for t in tags if key(t) < key("v" + version)), key=key, reverse=True):
        digest = full_digest(t)
        if digest:
            return t, digest
    raise Failed(f"No release older than {version} with a full zip found (run git fetch --tags)")


def full_digest(tag: str) -> str | None:
    """The sha256 of a release's full zip on GitHub, or None if it has none."""
    r = subprocess.run(["gh", "release", "view", tag, "--json", "assets"], cwd=REPO, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        need("not found" in r.stderr.lower(), f"Couldn't read release {tag} on GitHub: {r.stderr.strip()}")
        return None
    return {a["name"]: a["digest"] for a in json.loads(r.stdout)["assets"]}.get(full_name(tag[1:]))


def full_name(version: str) -> str:
    return f"Portfolio-Manager-Windows-{version}.zip"


def update_name(version: str) -> str:
    return f"Portfolio-Manager-App-Update-{version}.zip"


# ---- the data copy and the start check ----
def databases(install: Path) -> dict[str, Path]:
    """{"": the first profile's database, "2-mom": another profile's, ...}"""
    data = install / "data"
    return {"": data / "portfolio.db", **{p.parent.name: p for p in sorted(data.glob("profiles/*/portfolio.db"))}}


@contextlib.contextmanager
def data_copy(install: Path):
    """A temporary folder with a copy of every profile's data, deleted at the end."""
    folder = temp_folder("pm-data-")
    try:
        for path in databases(install).values():
            to = folder / path.relative_to(install / "data")
            to.parent.mkdir(parents=True, exist_ok=True)
            copy_db(path, to)
            c = sqlite3.connect(to)
            c.execute("DELETE FROM settings WHERE key IN ('backup_folder', 'watch_folder')")  # it only uses this folder
            c.commit()
            c.close()
            for f in [*path.parent.glob("*.csv"), *path.parent.glob("imports/*.csv")]:
                copy = to.parent / f.relative_to(path.parent)
                copy.parent.mkdir(exist_ok=True)
                shutil.copy2(f, copy)
        if (install / "data" / "profiles.json").exists():
            shutil.copy2(install / "data" / "profiles.json", folder)
        yield folder
    finally:
        remove(folder)


def temp_folder(prefix: str) -> Path:
    (HOME / "tmp").mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=HOME / "tmp"))


def remove(folder: Path) -> None:
    for _ in range(10):  # Windows can hold files for a moment after a program stops
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.5)
    raise Failed(f"Couldn't delete the temporary folder {folder}: delete it by hand")


def copy_db(src: Path, dst: Path) -> None:
    """A consistent copy of the database, checked. The original is opened read-only."""
    a = sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True)
    b = sqlite3.connect(dst)
    try:
        a.backup(b)
        need(b.execute("PRAGMA integrity_check").fetchone()[0] == "ok", f"{dst} is damaged")
        n = "SELECT COUNT(*) FROM accounts"
        need(a.execute(n).fetchone() == b.execute(n).fetchone(), f"{dst} doesn't match the data")
    finally:
        a.close()
        b.close()


# Runs main.py once, as a page would, and prints its errors and the button labels (the version is one of them)
RUN_ONCE = """
import json, sys
from streamlit.testing.v1 import AppTest
errors, labels = [], []
for profile in sys.argv[2:]:
    at = AppTest.from_file(sys.argv[1], default_timeout=60)
    at.query_params["profile"] = profile
    at.run()
    errors += [e.message for e in at.exception]
    labels.append([b.label for b in at.button])
print("RESULT" + json.dumps({"errors": errors, "labels": labels}))
"""


def start_check(app: Path, install: Path, version: str) -> None:
    python = install / "python" / "python.exe"
    with data_copy(install) as data:
        env = {**os.environ, "PORTFOLIO_DB": str(data / "portfolio.db"), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1"}
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        log = data / "server.log"
        with open(log, "wb") as out:
            server = subprocess.Popen([python, "-m", "streamlit", "run", "main.py", "--server.port", str(port)],
                                      cwd=app, env=env, stdout=out, stderr=out)
            try:
                need(healthy(server, port), "The app didn't start:\n" + log.read_text("utf-8", "replace"))
                # In the app folder, so that it finds main.py's own modules
                r = subprocess.run([python, "-c", RUN_ONCE, str(app / "main.py"), *(p or "main" for p in databases(install))], cwd=app, env=env,
                                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90 * len(databases(install)))
            finally:
                server.kill()  # only the one started here
                server.wait()
        found = re.search(r"^RESULT(.*)$", r.stdout, re.M)
        need(found, "main.py didn't finish:\n" + r.stderr[-2000:])
        page = json.loads(found[1])
        need(not page["errors"], f"main.py shows errors: {page['errors']}")
        need(all(any(re.search(rf"\bv?{re.escape(version)}\b", x) for x in labels) for labels in page["labels"]), f"The app doesn't show version {version}")
        text = log.read_text("utf-8", "replace")
        need("Traceback" not in text, "Errors in the app's log:\n" + text)
    print(f"Start check: healthy, no errors, shows {version}")


def healthy(server: subprocess.Popen, port: int) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    end = time.time() + 45
    while time.time() < end and server.poll() is None:
        try:
            if opener.open(f"http://127.0.0.1:{port}/_stcore/health", timeout=3).read() == b"ok":
                return True
        except OSError:
            time.sleep(0.4)
    return False


def write_files(files: dict[str, bytes], folder: Path) -> None:
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


# ---- zips ----
def released_zip(tag: str, digest: str) -> Path:
    """The full zip of a release: the one in the test folder, or downloaded. Its sha256 must match GitHub's."""
    name = full_name(tag[1:])
    path = ZIPS / name
    if not path.exists():
        print(f"Downloading {name}...")
        subprocess.run(["gh", "release", "download", tag, "-p", name, "-D", str(ZIPS)], cwd=REPO, check=True)
    need("sha256:" + sha256(path) == digest, f"{path} doesn't match the released file: delete it and run this again")
    return path


def personal_data(files: dict[str, bytes], install: Path) -> list[str]:
    """Problems found in {name: content}. The username and account numbers are looked up now, never stored here."""
    numbers = set()
    for path in databases(install).values():
        c = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            numbers |= {re.sub(r"\D", "", str(r[0])) for r in c.execute("SELECT number FROM accounts") if r[0]} - {""}
        finally:
            c.close()
    numbers |= {n[-4:] for n in numbers}
    checks = {"an email address": rb"[\w.+-]+@[\w-]+\.[a-z]{2,}",
              "a user folder path": rb"[a-z]:[\\/]+users[\\/]+\w|/home/\w|/users/\w"}
    for label, key in (("the Windows username", "USERNAME"), ("the PC name", "COMPUTERNAME")):
        if os.environ.get(key):
            checks[label] = rb"(?<![a-z0-9])" + re.escape(os.environ[key].encode()) + rb"(?![a-z0-9])"
    if numbers:
        checks["an account number"] = rb"(?<!\d)(?:" + "|".join(sorted(numbers)).encode() + rb")(?!\d)"
    found = []
    for name, content in files.items():
        if re.search(r"\.(db|sqlite3?|db-\w+)$|backup|__pycache__|\.pytest_cache|holdings[^/]*\.csv$", name, re.I) \
                and not name.endswith("app/defaults/sample_holdings.csv"):
            found.append(f"{name}: shouldn't be in a zip")
        found += [f"{name}: contains {label}" for label, pattern in checks.items() if re.search(pattern, content, re.I)]
    return found


def cmd_zips(a) -> None:
    files = commit_files(a.commit)
    version = version_of(files)
    tag, digest = last_full(a.commit, version)
    changed = git("diff", "--name-only", tag, a.commit).decode().splitlines()
    rebuild = {"tools/build.sh", "tools/requirements-windows.txt"} & set(changed)
    need(not rebuild, f"{', '.join(sorted(rebuild))} changed since {tag}: build the full zip with tools/build.sh")
    ZIPS.mkdir(parents=True, exist_ok=True)
    base = released_zip(tag, digest)
    mark = python_mark(*(git("cat-file", "blob", f"{a.commit}:tools/{n}") for n in ("build.sh", "requirements-windows.txt")))
    need(files["app/PYTHON.txt"].decode().strip() == mark, f"app/PYTHON.txt must say: {mark}")
    # The app installs any newer version straight over an old one, so the update zip has every top-level file that changed
    # since the first version that could do that
    first = git("tag", "--list", FIRST_SELF_UPDATE, "--merged", a.commit).decode().strip()
    if first and first != tag:
        changed += git("diff", "--name-only", first, a.commit).decode().splitlines()
    stamp = time.gmtime(int(git("show", "-s", "--format=%ct", a.commit)))[:6]  # the same commit gives the same zip

    def add(z: zipfile.ZipFile, name: str, content: bytes) -> None:
        info = zipfile.ZipInfo(name, stamp)
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, content)

    update, full = ZIPS / update_name(version), ZIPS / full_name(version)
    with zipfile.ZipFile(update, "w") as z:
        for n, content in files.items():
            if n.startswith("app/") or n == "CHANGELOG.md" or n in changed:
                add(z, n, content)
    replaced = (TOP + "app/", *(TOP + n for n in TOP_FILES))
    with zipfile.ZipFile(base) as old, zipfile.ZipFile(full, "w") as z:
        for i in old.infolist():
            if not i.filename.startswith(replaced):
                content = old.read(i.filename)
                z.writestr(copy(i), content, i.compress_type)  # a copy: writing changes the entry's position
        for n, content in files.items():
            add(z, TOP + n, content)

    # Check what was written, not what was meant to be
    with zipfile.ZipFile(base) as o, zipfile.ZipFile(full) as f, zipfile.ZipFile(update) as u:
        def python_files(z):
            return sorted((i.filename, i.file_size, i.CRC) for i in z.infolist() if i.filename.startswith(TOP + "python/"))
        need(python_files(o) and python_files(o) == python_files(f), "python\\ differs from the last release")
        others = {n: f.read(n) for n in f.namelist() if not n.startswith(TOP + "python/")}
        updates = {n: u.read(n) for n in u.namelist()}
        need(len(set(f.namelist())) == len(f.namelist()), "The full zip has a file twice")
        need(others == {**{TOP + n: c for n, c in files.items()}, TOP + "data/.keep": b""},
             "The full zip doesn't match the commit, or data\\ isn't empty")
        need(all(files.get(n) == c for n, c in updates.items()), "The update zip doesn't match the commit")
        before = {n: o.read(n) for n in o.namelist() if not n.startswith(TOP + "python/")}
        kept = {n: c for n, c in before.items() if not n.startswith(TOP + "app/") or n in others}
        need({**kept, **{TOP + n: c for n, c in updates.items()}} == others, f"{tag} plus the update zip isn't the full zip")
        problems = personal_data({**others, **{"update zip " + n: c for n, c in updates.items()}}, a.install)
        need(not problems, "Personal data check:\n  " + "\n  ".join(problems))
        print(f"Zips for {version} ({git('rev-parse', a.commit).decode().strip()}), python\\ the same as {tag}, no personal data found")
        print("Update zip has app\\ and " + ", ".join(n for n in updates if not n.startswith("app/")))
    for p in (update, full):
        print(f"{p.name}  {p.stat().st_size:,} bytes  sha256 {sha256(p)}")
    print(f"In {ZIPS}")


# ---- install ----
def same_data(a: Path, b: Path) -> bool:
    """Do two databases hold exactly the same? Both are opened read-only."""
    dumps = []
    for p in (a, b):
        with contextlib.closing(sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)) as c:
            dumps.append("\n".join(c.iterdump()))
    return dumps[0] == dumps[1]


def running(install: Path) -> bool:
    """Is the app open: its port answers, or a program from its folder is running."""
    with socket.socket() as s:
        s.settimeout(1)
        if s.connect_ex(("127.0.0.1", APP_PORT)) == 0:
            return True
    script = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; (Get-CimInstance Win32_Process).ExecutablePath"
    out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, check=True).stdout
    folder = str(install).lower() + "\\"
    return any(p.strip().lower().startswith(folder) for p in out.decode("utf-8", "replace").splitlines())


def installed(install: Path) -> dict[str, bytes]:
    paths = [p for p in (install / "app").rglob("*") if p.is_file()] + [install / n for n in TOP_FILES]
    return {p.relative_to(install).as_posix(): p.read_bytes() for p in paths if p.exists()}


def put(files: dict[str, bytes], install: Path) -> None:
    """Make app\\ and the top-level files exactly `files`. Every file is written, whatever its date and size."""
    for n in installed(install):
        if n not in files:
            (install / n).unlink()
    write_files(files, install)
    need(installed(install) == files, "The installed files don't match")


def before_prefix(profile: str) -> str:
    return f"portfolio-{profile}-before-" if profile else "portfolio-before-"


def cmd_install(a) -> None:
    install = a.install
    files = commit_files(a.commit)
    version = version_of(files)
    update = ZIPS / update_name(version)
    need(update.exists(), f"{update} is missing: run zips first")
    with zipfile.ZipFile(update) as z:
        need(all(files.get(n) == z.read(n) for n in z.namelist()), "The update zip doesn't match the commit")
    need(not running(install), "Portfolio Manager is running. Ask for it to be closed; nothing was changed")

    dbs = databases(install)
    before = {k: sha256(p) for k, p in dbs.items()}
    backups = install / "backups"
    backups.mkdir(exist_ok=True)
    for profile, db in dbs.items():
        newest = max(backups.glob(f"{before_prefix(profile)}*.db"), key=lambda p: p.stat().st_mtime, default=None)
        if newest and same_data(db, newest):
            print(f"Backup: nothing changed since {newest.name}")
            continue
        name = f"{before_prefix(profile)}{version}-{dt.date.today()}"
        backup, n = backups / f"{name}.db", 1
        while backup.exists():  # an earlier try today: keep that one too
            n += 1
            backup = backups / f"{name}-{n}.db"
        copy_db(db, backup)
        print(f"Backup: {backup.name} (opens fine)")

    old = installed(install)
    safe = temp_folder("pm-old-app-")  # on disk too, in case this is interrupted
    write_files(old, safe)
    try:
        need(not running(install), "Portfolio Manager was opened. Nothing was replaced")
        put(files, install)
        print(f"Installed {len(files)} files, all identical to the commit")
        start_check(install / "app", install, version)
        need(installed(install) == files, "The start check changed the installed files")
        need({k: sha256(p) for k, p in databases(install).items()} == before, "The database changed during the install")
    except BaseException:
        print("Failed: putting the old version back", file=sys.stderr)
        try:
            put(old, install)
        except BaseException:
            print(f"COULDN'T PUT IT BACK. The old files are in {safe}", file=sys.stderr)
            raise
        remove(safe)
        print(f"The old version ({version_of(old)}) is back", file=sys.stderr)
        raise
    remove(safe)

    for profile in dbs:  # each profile keeps its own newest ones
        newest = sorted(backups.glob(f"{before_prefix(profile)}*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in newest[KEEP_BACKUPS:]:
            p.unlink()
            print(f"Deleted the old backup {p.name}")
    if (ZIPS / full_name(version)).exists():  # keep only the latest published full zip, for the next release
        keep = full_name(version if full_digest("v" + version) else last_full(a.commit, version)[0][1:])
        for p in ZIPS.glob("*.zip"):
            if p.name != keep:
                p.unlink()
    print(f"{version} is installed")


# ---- the other commands ----
def cmd_start_check(a) -> None:
    files = commit_files(a.commit)
    folder = temp_folder("pm-app-")
    try:
        write_files(files, folder)
        start_check(folder / "app", a.install, version_of(files))
    finally:
        remove(folder)


def cmd_setup(a) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    if not VENV_PYTHON.exists():
        subprocess.run([sys.executable, "-m", "venv", str(HOME / "venv")], check=True)
    subprocess.run([VENV_PYTHON, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-r",
                    str(REPO / "tools" / "requirements-windows.txt"),  # the exact packages the app ships with
                   
                    "pytest", "pyflakes", "playwright"], check=True)
    print(f"Test folder ready: {HOME}")


def cmd_test(a) -> None:
    need(VENV_PYTHON.exists(), "Run setup first")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    tests = subprocess.run([VENV_PYTHON, "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"], cwd=REPO, env=env).returncode
    lint = subprocess.run([VENV_PYTHON, "-m", "pyflakes", "app", "tests", "tools"], cwd=REPO, env=env).returncode
    need(tests == 0 and lint == 0, "Unit tests failed" if tests else "pyflakes found warnings")
    print("Unit tests and pyflakes passed")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, run in (("setup", cmd_setup), ("test", cmd_test), ("start-check", cmd_start_check), ("zips", cmd_zips),
                      ("install", cmd_install)):
        p = commands.add_parser(name)
        p.set_defaults(run=run)
        if name not in ("setup", "test"):
            p.add_argument("--install", type=lambda x: Path(x).resolve(), required=True, help="the installed Portfolio Manager folder")
            p.add_argument("--commit", default="HEAD")
    a = parser.parse_args()
    try:
        if "install" in a:
            need((a.install / "data" / "portfolio.db").exists() and (a.install / "python" / "python.exe").exists(),
                 f"{a.install} isn't an installed Portfolio Manager with data")
        if "commit" in a:  # a tag or branch works too
            a.commit = git("rev-parse", "--verify", a.commit + "^{commit}").decode().strip()
        a.run(a)
    except (Failed, OSError, sqlite3.Error, subprocess.SubprocessError, zipfile.BadZipFile) as e:
        detail = getattr(e, "stderr", None)
        print(f"FAILED: {e}" + (f"\n{detail.decode('utf-8', 'replace')}" if isinstance(detail, bytes) else ""), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
