"""Starts the local server and opens the app in the browser."""

from __future__ import annotations

import argparse
import logging
import mimetypes
import os
import socket
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from .config import Settings
from .server import create_app


def _free_port(preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if os.name == "posix":  # On Windows this option would hide that the port is taken.
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("0.0.0.0", port))
                return port
            except OSError:
                continue
    raise SystemExit("Boş bir bağlantı noktası bulunamadı. Açık programları kapatıp tekrar dene.")


def _already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1) as reply:
            return b'"exports_dir"' in reply.read()
    except (OSError, ValueError):
        return False


def main() -> None:
    parser = argparse.ArgumentParser(prog="rosa", description="Rosa Tikitoko klip stüdyosu")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="tarayıcıyı kendiliğinden açma")
    parser.add_argument("--only-this-computer", action="store_true", help="telefondan erişimi kapat")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # Windows registries sometimes map .js to text/plain, which browsers refuse to run as a module.
    for ext, kind in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".wasm", "application/wasm"),
                      (".css", "text/css"), (".svg", "image/svg+xml"), (".ttf", "font/ttf"), (".woff2", "font/woff2")):
        mimetypes.add_type(kind, ext)

    if _already_running(args.port):
        print("Rosa Tikitoko zaten açık, tarayıcıda gösteriyorum.")
        if not args.no_browser:
            webbrowser.open(f"http://localhost:{args.port}")
        return
    port = _free_port(args.port)
    url = f"http://localhost:{port}"
    app = create_app(Settings(), port=port)
    print(f"\n  Rosa Tikitoko hazır: {url}\n  Kapatmak için bu pencerede Ctrl+C'ye bas.\n")
    if not args.no_browser:
        def launch() -> None:
            for _ in range(60):
                if _already_running(port):
                    webbrowser.open(url)
                    return
                time.sleep(0.25)
        threading.Thread(target=launch, daemon=True).start()
    host = "127.0.0.1" if args.only_this_computer else "0.0.0.0"
    uvicorn.run(app, host=host, port=port, log_level="warning", timeout_graceful_shutdown=2)


if __name__ == "__main__":
    main()
