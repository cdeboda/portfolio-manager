"""Quit button support: stop the whole app (and so the launcher window) after the page gets its last update."""
from __future__ import annotations

import os
import threading

_started = False
_lock = threading.Lock()


def _exit(code: int = 0) -> None:  # replaced in tests so the test runner keeps going
    os._exit(code)  # exit code 0 so the launcher doesn't keep its window open


def stop_soon(delay: float = 1.5, *code: int) -> bool:
    """Stop the app after `delay` seconds, once, with this exit code if there is one. Returns False if a stop is already on its way."""
    global _started
    with _lock:
        if _started:
            return False
        _started = True
    t = threading.Timer(delay, lambda: _exit(*code))
    t.daemon = True
    t.start()
    return True
