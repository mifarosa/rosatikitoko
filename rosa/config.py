"""Paths and persisted user settings."""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import threading
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = PACKAGE_DIR / "assets"
FONTS_DIR = ASSETS_DIR / "fonts"
WEB_DIR = PACKAGE_DIR / "web"

DEFAULTS: dict[str, Any] = {
    "whisper_model": "large-v3-turbo",
    "language": "tr",
    "max_height": 1080,
    "handle": "",
    "encoder": "auto",
    "cookies_browser": "",
    "anthropic_api_key": "",
    "claude_model": "claude-opus-5-6",
    "tiktok_client_key": "",
    "tiktok_client_secret": "",
    "tiktok_tokens": None,
    "last_edit": None,
    "lan_token": "",
}

# Values that must never be sent to the browser.
SECRET_KEYS = {"anthropic_api_key", "tiktok_client_secret", "tiktok_tokens", "lan_token"}


def home_dir() -> Path:
    override = os.environ.get("ROSA_HOME")
    return Path(override).expanduser() if override else Path.home() / "RosaTikitoko"


def write_json(path: Path, data: Any) -> None:
    """Write JSON atomically so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Settings:
    """Thread-safe settings stored next to the user's projects."""

    def __init__(self, home: Path | None = None):
        self.home = home or home_dir()
        self.path = self.home / "settings.json"
        self._lock = threading.RLock()
        self._data = dict(DEFAULTS)
        self.home.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                stored = json.loads(self.path.read_text("utf-8"))
                self._data.update({k: v for k, v in stored.items() if k in DEFAULTS})
            except (ValueError, OSError):
                # Keep the unreadable file for inspection instead of silently overwriting it.
                self.path.replace(self.path.with_suffix(".bozuk.json"))
        if not self._data["lan_token"]:
            self.update({"lan_token": secrets.token_urlsafe(12)})

    @property
    def projects_dir(self) -> Path:
        return self.home / "projeler"

    @property
    def exports_dir(self) -> Path:
        return self.home / "klipler"

    @property
    def models_dir(self) -> Path:
        return self.home / "modeller"

    def __getitem__(self, key: str) -> Any:
        with self._lock:
            return self._data[key]

    def update(self, values: dict[str, Any]) -> None:
        unknown = values.keys() - DEFAULTS.keys()
        if unknown:
            raise KeyError(f"Bilinmeyen ayar: {', '.join(sorted(unknown))}")
        with self._lock:
            self._data.update(values)
            write_json(self.path, self._data)
            if os.name == "posix":
                self.path.chmod(0o600)

    def public(self) -> dict[str, Any]:
        with self._lock:
            data = {k: v for k, v in self._data.items() if k not in SECRET_KEYS}
            data["has_anthropic_key"] = bool(self._data["anthropic_api_key"])
            data["has_tiktok_secret"] = bool(self._data["tiktok_client_secret"])
            data["tiktok_connected"] = bool(self._data["tiktok_tokens"])
            return data
