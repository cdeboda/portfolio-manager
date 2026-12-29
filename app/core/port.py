"""Is the app's port free? run.py asks this before it starts the app.

Without this, the app stops with a technical message when the port is taken. A port that's only taken for a moment
is waited for."""
from __future__ import annotations

import socket
import sys
import time
import urllib.request

FREE, OPEN, BUSY = "free", "open", "busy"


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


def check(port: int, wait: float = 10, running_after: float = 3, pause: float = 0.5) -> str:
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

