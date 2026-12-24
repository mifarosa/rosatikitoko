"""Prepares the environment, then starts the app.

The launchers run this before anything is installed, so it uses the standard library only.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
STAMP = VENV / "rosa.json"
PORT = 8765
DAY = 24 * 3600


def uv(*args: str, **options) -> int:
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}  # Points at the launcher's own environment.
    return subprocess.run([os.environ.get("UV", "uv"), *args], cwd=ROOT, env=env, **options).returncode


def read_stamp() -> dict:
    try:
        return json.loads(STAMP.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def install(stamp: dict) -> dict:
    """Install what uv.lock asks for, but only when it changed since the last start."""
    lock = hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest()
    if PYTHON.exists() and stamp.get("lock") == lock:
        return stamp
    print("Gerekli parçalar kuruluyor. İlk seferinde birkaç dakika sürebilir.\n", flush=True)
    if uv("sync", "--frozen", "--no-dev", "--inexact"):
        raise SystemExit("\nKurulum tamamlanamadı. İnternetini kontrol edip tekrar dene.")
    # Without a time the next step runs too, because this one may have brought back an older yt-dlp.
    return {"lock": lock}


def update_ytdlp(stamp: dict) -> dict:
    """Video sites change often and yt-dlp follows them, so look for a new version once a day."""
    if time.time() - stamp.get("checked", 0) < DAY:
        return stamp
    print("Site desteği güncelleniyor.", flush=True)
    try:
        failed = uv("pip", "install", "--quiet", "--python", str(PYTHON), "--upgrade-package", "yt-dlp",
                    "--upgrade-package", "yt-dlp-ejs", "yt-dlp[curl-cffi,default,deno]", capture_output=True, timeout=120)
    except subprocess.TimeoutExpired:
        failed = 1
    return stamp if failed else {**stamp, "checked": time.time()}


def already_open() -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", PORT)) == 0


def main() -> int:
    if not (PYTHON.exists() and already_open()):  # Never swap files under a running app.
        before = read_stamp()
        after = update_ytdlp(install(before))
        if after != before:
            STAMP.write_text(json.dumps(after), "utf-8")
    command = [str(PYTHON), "-m", "rosa", *sys.argv[1:]]
    os.chdir(ROOT)
    if os.name == "posix":
        os.execv(command[0], command)
    try:
        return subprocess.call(command)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
