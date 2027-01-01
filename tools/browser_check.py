"""Opens the app in a hidden browser on a copy of a database and checks the screens you name.

    python tools/browser_check.py --db data/portfolio.db --tabs Overview
    python tools/browser_check.py --db data/portfolio.db --tabs all --settings all --themes dark,light --shots shots

Name only the screens that changed. Check both themes when colors or layout changed. It fails (exit code 1) on an
app error, a browser error, a page wider than the window, or a screen that doesn't open. It doesn't judge how a
screen looks: use --shots and look at the pictures. They can show real balances, so keep them out of the repository.

Needs Playwright for Python and its Chromium, or an installed browser (--browser chrome). The database is copied to a temporary folder (deleted at the end) and
internet use is turned off in the copy. The app runs with --python (default: the Python running this script).
"""
import argparse
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_FOLDER = Path.home() / "Claude" / "portfolio-manager-build"  # the same one as release.py; used if it's there
TABS = ["Overview", "Sectors", "Holdings", "Activity", "Rebalance", "Targets"]
SETTINGS = ["Accounts", "Import", "Groups", "Rebalancing", "Market data", "Profiles", "Appearance", "Backup", "About"]


def pick(text: str, names: list[str]) -> list[str]:
    if text == "all":
        return names
    chosen = [t.strip() for t in text.split(",") if t.strip()]
    unknown = [c for c in chosen if c not in names]
    if unknown:
        sys.exit(f"Unknown screen: {', '.join(unknown)}. Choose from: {', '.join(names)}")
    return chosen


def copy_db(src: Path, dst: Path) -> None:
    if not src.is_file():
        sys.exit(f"No database at {src}")
    a, b = sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True), sqlite3.connect(dst)
    a.backup(b)
    for key, value in (("use_internet", "0"), ("auto_import", "0"), ("activity_import", "0"), ("theme", ""),  # "" follows the browser
                       ("backup_folder", ""), ("watch_folder", "")):  # never the real backups or import folder
        b.execute("INSERT INTO settings(key, value) VALUES (?, ?) "
                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
    b.commit()
    a.close()
    b.close()


def start(python: str, app: Path, db: Path, log) -> tuple[subprocess.Popen, str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "PORTFOLIO_DB": str(db), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}
    p = subprocess.Popen([python, "-m", "streamlit", "run", "main.py", "--server.port", str(port), "--server.headless", "true"],
                         cwd=app, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://localhost:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(120):
        if p.poll() is not None:
            break
        try:
            if opener.open(f"http://127.0.0.1:{port}/_stcore/health", timeout=2).status == 200:
                return p, url
        except OSError:
            time.sleep(0.5)
    p.kill()
    p.wait()
    raise RuntimeError("the app didn't start")


def settle(page) -> None:
    """Wait until Streamlit has finished running."""
    page.wait_for_timeout(500)
    page.wait_for_function("() => !document.querySelector('[data-testid=stStatusWidget]')", timeout=60000)
    page.wait_for_timeout(500)


def check(page, name: str, shots: Path | None, problems: list[str]) -> None:
    settle(page)
    for e in page.locator('[data-testid="stException"]:visible').all():
        problems.append(f"{name}: app error: {e.inner_text()[:300]}")
    if page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1"):
        problems.append(f"{name}: wider than the window")
    if shots:
        page.screenshot(path=shots / f"{name.lower().replace(' ', '-')}.png")
    print("checked", name)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True, type=Path, help="database to copy; the original is only read")
    ap.add_argument("--app", type=Path, default=ROOT / "app", help="the app folder to run")
    ap.add_argument("--python", default=sys.executable, help="Python that runs the app, e.g. python/python.exe")
    ap.add_argument("--tabs", default="Overview", help='comma-separated, "all", or "" for none')
    ap.add_argument("--settings", default="", help='Settings sections, comma-separated or "all"')
    ap.add_argument("--themes", default="dark", help="dark, light or dark,light")
    ap.add_argument("--width", type=int, default=1440)
    ap.add_argument("--shots", type=Path, help="save a screenshot of each screen in this folder")
    ap.add_argument("--browser", default="", help='an installed browser, "chrome" or "msedge" (default: Playwright\'s own)')
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles can't print the minus sign or emoji otherwise
    tabs, sections, themes = pick(a.tabs, TABS), pick(a.settings, SETTINGS), pick(a.themes, ["dark", "light"])
    from playwright.sync_api import sync_playwright
    if a.shots:
        a.shots.mkdir(parents=True, exist_ok=True)

    problems: list[str] = []
    if TEST_FOLDER.is_dir():
        (TEST_FOLDER / "tmp").mkdir(exist_ok=True)
        tempfile.tempdir = str(TEST_FOLDER / "tmp")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        copy_db(a.db, Path(tmp) / "check.db")
        log_path = Path(tmp) / "app.log"
        with open(log_path, "wb") as log:
            server, url = start(a.python, a.app, Path(tmp) / "check.db", log)
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(channel=a.browser or None)
                    for theme in themes:
                        page = browser.new_page(viewport={"width": a.width, "height": 1000}, color_scheme=theme)
                        page.on("pageerror", lambda e, t=theme: problems.append(f"{t}: browser error: {e}"))
                        page.set_default_timeout(15000)
                        page.goto(url)
                        page.locator(".st-key-main_tabs [role=tab]").first.wait_for(timeout=60000)
                        for tab in tabs:
                            page.locator(".st-key-main_tabs [role=tab]", has_text=tab).first.click()
                            check(page, f"{theme} {tab}", a.shots, problems)
                        if sections:
                            page.locator(".st-key-open_settings button:visible").first.click()
                        for s in sections:
                            page.locator(".st-key-settings_nav [role=radiogroup] label").nth(SETTINGS.index(s)).click()
                            check(page, f"{theme} Settings {s}", a.shots, problems)
                        page.close()
                    browser.close()
            finally:
                server.terminate()
                server.wait(timeout=20)
        for line in log_path.read_text(errors="replace").splitlines():
            if line.startswith("Traceback") or "Uncaught app exception" in line:
                problems.append(f"app log: {line}")
    print("\n".join(["PROBLEMS:"] + problems) if problems else "No problems found.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
