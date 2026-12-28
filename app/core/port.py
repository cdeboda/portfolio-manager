"""Run by "Portfolio Manager.bat" before the app: is its port free? Exit code FREE, OPEN or BUSY.

Without this, the app stops with a technical message when the port is taken. A port that's only taken for a moment
is waited for. Any other exit code means the check itself failed, and the launcher starts the app as usual."""
from __future__ import annotations

import socket
import sys
import time
import urllib.request
import webbrowser

FREE, OPEN, BUSY = 0, 10, 11


def is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if sys.platform != "win32":  # as the app's server does; on Windows it would allow a port that's in use
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def answers(port: int) -> bool:
    """Whether the app (or another Streamlit app) is running there."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never route localhost through a proxy
    try:
        with opener.open(f"http://127.0.0.1:{port}/_stcore/health", timeout=2) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001 - something else, or nothing, is there
        return False


def check(port: int, wait: float = 10, running_after: float = 3, pause: float = 0.5) -> int:
    """FREE as soon as the port is, OPEN when the app still answers after `running_after` seconds (one that was just
    quit stops within that time), or BUSY after `wait` seconds."""
    start, told = time.monotonic(), False
    while not is_free(port):
        gone = time.monotonic() - start
        if gone >= running_after and answers(port):
            return OPEN
        if gone >= wait:
            return BUSY
        if not told:
            print(f"Waiting for port {port}, which is in use...", flush=True)
            told = True
        time.sleep(pause)
    return FREE


if __name__ == "__main__":
    number = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    result = check(number)
    if result == OPEN:
        print("Portfolio Manager is already running. Opening it in your browser.")
        webbrowser.open(f"http://localhost:{number}")
    elif result == BUSY:
        print(f"\nPortfolio Manager can't start: another program is using port {number}, which the app needs.\n"
              "Close this window and start the app again in a minute. If that doesn't help, restart your PC.\n"
              "Your data isn't affected.\n")
    sys.exit(result)
