"""Projects on disk: one folder and one JSON file per source video."""

from __future__ import annotations

import copy
import json
import logging
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import write_json

log = logging.getLogger("rosa")
_ID = re.compile(r"^[0-9a-f]{12}$")


class NotFound(KeyError):
    pass


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Store:
    def __init__(self, root: Path):
        self.root = root
        self._lock = threading.RLock()
        self._projects: dict[str, dict] = {}
        root.mkdir(parents=True, exist_ok=True)
        for file in root.glob("*/proje.json"):
            try:
                data = json.loads(file.read_text("utf-8"))
                self._projects[data["id"]] = data
            except (ValueError, KeyError, OSError):
                log.warning("skipping unreadable project %s", file)

    def folder(self, pid: str) -> Path:
        if not _ID.match(pid):
            raise NotFound(pid)
        return self.root / pid

    def clip_folder(self, pid: str, cid: str) -> Path:
        if not _ID.match(cid):
            raise NotFound(cid)
        return self.folder(pid) / cid

    def list(self) -> list[dict]:
        with self._lock:
            rows = sorted(self._projects.values(), key=lambda p: p["touched"], reverse=True)
            return copy.deepcopy(rows)

    def get(self, pid: str) -> dict:
        with self._lock:
            if pid not in self._projects:
                raise NotFound(pid)
            return copy.deepcopy(self._projects[pid])

    def clip(self, pid: str, cid: str) -> dict:
        for clip in self.get(pid)["clips"]:
            if clip["id"] == cid:
                return clip
        raise NotFound(cid)

    def create(self, source: dict[str, Any]) -> dict:
        project = {"id": new_id(), "created": time.time(), "touched": time.time(), "source": source, "clips": []}
        with self._lock:
            self._projects[project["id"]] = project
            self._save(project)
            return copy.deepcopy(project)

    def change(self, pid: str, edit: Callable[[dict], None]) -> dict:
        """Apply a change under the lock, so parallel jobs never overwrite each other's results."""
        with self._lock:
            if pid not in self._projects:
                raise NotFound(pid)
            draft = copy.deepcopy(self._projects[pid])
            edit(draft)
            draft["touched"] = time.time()
            self._projects[pid] = draft
            self._save(draft)
            return copy.deepcopy(draft)

    def change_clip(self, pid: str, cid: str, edit: Callable[[dict], None]) -> dict:
        found: dict = {}

        def apply(project: dict) -> None:
            for clip in project["clips"]:
                if clip["id"] == cid:
                    edit(clip)
                    found.update(clip)
                    return
            raise NotFound(cid)

        self.change(pid, apply)
        return copy.deepcopy(found)

    def delete(self, pid: str) -> None:
        folder = self.folder(pid)
        with self._lock:
            if self._projects.pop(pid, None) is None:
                raise NotFound(pid)
        shutil.rmtree(folder, ignore_errors=True)

    def _save(self, project: dict) -> None:
        write_json(self.folder(project["id"]) / "proje.json", project)
