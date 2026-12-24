"""Small conveniences that need the user's own desktop: file dialogs, folders, nearby videos."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".ts", ".m4v", ".mpg", ".mpeg", ".wmv"}
_WINDOWS_DIALOG = """
Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$d = New-Object System.Windows.Forms.OpenFileDialog
$d.Filter = 'Video|*.mp4;*.mkv;*.mov;*.webm;*.avi;*.flv;*.ts;*.m4v;*.mpg;*.mpeg;*.wmv|Hepsi|*.*'
$owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true}
if ($d.ShowDialog($owner) -eq 'OK') { $d.FileName }
"""


def can_pick() -> bool:
    if sys.platform in ("darwin", "win32"):
        return True
    has_screen = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return has_screen and bool(shutil.which("zenity") or shutil.which("kdialog"))


def pick_video() -> Path | None:
    """Open the system's own file dialog, so large videos are used in place instead of being copied."""
    if sys.platform == "darwin":
        script = 'tell application "System Events" to activate\nPOSIX path of (choose file with prompt "Video seç" of type {"public.movie"})'
        cmd = ["osascript", "-e", script]
    elif sys.platform == "win32":
        cmd = ["powershell", "-NoProfile", "-STA", "-Command", _WINDOWS_DIALOG]
    elif shutil.which("zenity"):
        cmd = ["zenity", "--file-selection", "--title=Video seç"]
    else:
        cmd = ["kdialog", "--getopenfilename", str(Path.home())]
    done = subprocess.run(cmd, capture_output=True, timeout=600, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    chosen = done.stdout.decode("utf-8", "replace").strip()
    return Path(chosen) if done.returncode == 0 and chosen and Path(chosen).is_file() else None


def reveal(path: Path) -> None:
    """Show a file in Finder, Explorer or the Linux file manager."""
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    elif sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(path)])
    elif shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(path.parent)])


def nearby_videos(limit: int = 12) -> list[dict]:
    """Recent videos in the usual folders, newest first."""
    home = Path.home()
    folders = [home / name for name in ("Downloads", "İndirilenler", "Videos", "Movies", "Desktop", "Masaüstü")]
    found: dict[Path, tuple[float, int]] = {}
    for folder in folders:
        try:
            for entry in os.scandir(folder):
                if entry.is_file() and Path(entry.name).suffix.lower() in VIDEO_EXT and not entry.name.startswith("."):
                    stat = entry.stat()
                    if stat.st_size > 200_000:
                        found[Path(entry.path)] = (stat.st_mtime, stat.st_size)
        except OSError:
            continue  # Folder missing, or macOS has not granted access.
    newest = sorted(found.items(), key=lambda kv: kv[1][0], reverse=True)[:limit]
    return [{"path": str(p), "file": p.name, "name": p.stem, "folder": p.parent.name, "size": size, "modified": when}
            for p, (when, size) in newest]
