"""Opens the browser once the app's server answers, so the first page never shows "can't connect".

Started in the background by "Portfolio Rebalancer.bat". Gives up quietly after 2 minutes."""
import sys
import time
import urllib.request
import webbrowser

URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8765"
# Check the server at 127.0.0.1 (where it listens): "localhost" can try IPv6 first and stall ~2 s per check.
CHECK = URL.replace("://localhost", "://127.0.0.1", 1)
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never route localhost through a proxy

deadline = time.time() + 120
while time.time() < deadline:
    try:
        with opener.open(CHECK + "/_stcore/health", timeout=2) as r:
            if r.status == 200:
                webbrowser.open(URL)
                break
    except Exception:  # noqa: BLE001 - not up yet
        pass
    time.sleep(0.5)
