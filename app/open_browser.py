"""Opens the browser once the app's server answers, so the first page never shows "can't connect".

Started in the background by "Start Portfolio Rebalancer.bat". Gives up quietly after 2 minutes."""
import sys
import time
import urllib.request
import webbrowser

URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8765"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never route localhost through a proxy

deadline = time.time() + 120
while time.time() < deadline:
    try:
        with opener.open(URL + "/_stcore/health", timeout=2) as r:
            if r.status == 200:
                webbrowser.open(URL)
                break
    except Exception:  # noqa: BLE001 - not up yet
        pass
    time.sleep(0.5)
