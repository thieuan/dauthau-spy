"""Desktop app launcher: starts FastAPI on localhost and opens Edge/Chrome in --app mode."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from dauthau_spy.web.app import create_app


def _find_free_port(preferred: int = 8765) -> int:
    for port in (preferred, *range(8766, 8790)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _find_chromium_browser() -> str | None:
    candidates = [
        shutil.which("msedge"),
        shutil.which("chrome"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


def _open_app_window(url: str) -> None:
    time.sleep(0.9)
    browser = _find_chromium_browser()
    if browser:
        try:
            subprocess.Popen(
                [browser, f"--app={url}", "--window-size=1360,860"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    webbrowser.open(url)


def main() -> None:
    host = "127.0.0.1"
    port = int(os.environ.get("DAUTHAU_SPY_PORT", "0")) or _find_free_port(8765)
    db_path = os.environ.get("DAUTHAU_SPY_DB", "data/dauthau_spy.db")
    no_browser = "--no-browser" in sys.argv

    app = create_app(db_path=db_path)
    url = f"http://{host}:{port}"

    print(f"[dauthau-spy] Dang khoi dong tai {url} (DB: {db_path})")
    if not no_browser:
        threading.Thread(target=_open_app_window, args=(url,), daemon=True).start()

    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
