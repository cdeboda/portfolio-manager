"""Started by "Portfolio Manager.bat": runs the app and opens it in the browser. When the app stops to install an update,
this installs it and starts the new version in the same window (see core/updates.py). Standard library only."""
import os
import subprocess
import sys
import tempfile
import webbrowser

APP = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP)
sys.path.insert(0, APP)
from core import port as ports  # noqa: E402
from core import updates  # noqa: E402

PORT = 8765


def main() -> int:
    if "--finish-update" in sys.argv:
        return updates.finish(ROOT)
    show = "--no-browser" not in sys.argv
    port = next((int(x[7:]) for x in sys.argv if x.startswith("--port=")), PORT)
    address = f"http://localhost:{port}"
    os.environ.setdefault("PORTFOLIO_DB", os.path.join(ROOT, "data", "portfolio.db"))
    updates.clean()
    print("Starting Portfolio Manager...", flush=True)
    state = ports.check(port)
    if state == ports.OPEN:
        print("Portfolio Manager is already running. Opening it in your browser.")
        if show:
            webbrowser.open(address)
        return 0 if show else 1
    if state == ports.BUSY:
        print(f"\nPortfolio Manager can't start: another program is using port {port}, which the app needs.\n"
              "Close this window and start the app again in a minute. If that doesn't help, restart your PC.\n"
              "Your data isn't affected.\n")
        return 1
    print(f"Your browser opens at {address} as soon as the app is ready.\nClose this window to stop the app.", flush=True)
    if show:  # it waits for the app to answer, so the first page is never blank
        quiet = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        subprocess.Popen([quiet if os.path.exists(quiet) else sys.executable, os.path.join(APP, "core", "open_browser.py"), address])
    handle, wanted = tempfile.mkstemp(prefix=updates.WANTED, dir=updates._temp())
    os.close(handle)
    try:
        app = subprocess.Popen([sys.executable, "-m", "streamlit", "run", "main.py", "--server.port", str(port)], cwd=APP,
                               env={**os.environ, updates.HANDOVER: wanted})
        while True:
            try:
                code = app.wait()
                break
            except KeyboardInterrupt:  # Ctrl+C stops the app too, which then ends by itself
                pass
        with open(wanted, encoding="utf-8") as f:
            work = f.read()
    finally:
        os.remove(wanted)
    if code == updates.INSTALL and work:
        return updates.install(ROOT, work, port)
    return code


if __name__ == "__main__":
    result = main()
    sys.stdout.flush()
    sys.exit(result)
