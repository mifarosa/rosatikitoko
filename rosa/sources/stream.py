"""Lets the browser play a source without downloading it first.

Three routes, picked in rosa.sources.ytdlp.preview_source:
  file     a plain MP4 on a remote server, relayed with range requests
  hls      a remote HLS playlist, relayed with rewritten addresses
  convert  anything else: short segments are converted by ffmpeg only when the player asks for them
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urljoin

import httpx

from ..media.ffmpeg import run
from ..media.section import StreamInput, tone_map

SEGMENT = 4.0
KEEP_SEGMENTS = 90
_URI = re.compile(r'URI="([^"]+)"')
_FORWARD = ("content-type", "content-length", "content-range", "accept-ranges", "last-modified", "etag")


class UpstreamError(RuntimeError):
    """The source site refused with a status, or could not be reached at all (no status)."""

    def __init__(self, status: int = 0):
        super().__init__(f"Kaynak site videoyu göndermedi ({status})." if status
                         else "Kaynak siteye ulaşılamadı. İnternetini kontrol edip tekrar dene.")
        self.status = status


class Relay:
    """Fetches remote media for the browser. Only addresses seen in this project's playlists are allowed."""

    def __init__(self) -> None:
        self.client = httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(20, read=60),
                                        limits=httpx.Limits(max_connections=20))
        self._known: dict[str, OrderedDict[str, str]] = {}

    def _remember(self, pid: str, url: str) -> str:
        table = self._known.setdefault(pid, OrderedDict())
        token = hashlib.sha256(url.encode()).hexdigest()[:20]
        table[token] = url
        table.move_to_end(token)
        while len(table) > 40000:
            table.popitem(last=False)
        return token

    def lookup(self, pid: str, token: str) -> str | None:
        return self._known.get(pid, {}).get(token)

    def forget(self, pid: str) -> None:
        self._known.pop(pid, None)

    async def open(self, source: StreamInput, url: str, range_header: str | None) -> tuple[int, dict, httpx.Response]:
        headers = {k: v for k, v in source.headers.items() if k.lower() not in ("host", "accept-encoding")}
        headers["Accept-Encoding"] = "identity"
        if range_header:
            headers["Range"] = range_header
        try:
            response = await self.client.send(self.client.build_request("GET", url, headers=headers), stream=True)
        except httpx.HTTPError as exc:
            raise UpstreamError() from exc
        if response.status_code >= 400:
            await response.aclose()
            raise UpstreamError(response.status_code)
        return response.status_code, {k: v for k, v in response.headers.items() if k.lower() in _FORWARD}, response

    async def playlist(self, pid: str, source: StreamInput, url: str) -> str:
        _, _, response = await self.open(source, url, None)
        try:
            text = (await response.aread()).decode("utf-8", "replace")
        finally:
            await response.aclose()
        return self.rewrite(pid, text, str(response.url))

    def rewrite(self, pid: str, text: str, base: str) -> str:
        """Point every address in a playlist back at this app."""

        def local(uri: str) -> str:
            full = urljoin(base, uri)
            kind = "m3u8" if ".m3u8" in full.split("?")[0].lower() else "bin"
            return f"{self._remember(pid, full)}.{kind}"

        out = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                line = _URI.sub(lambda m: f'URI="{local(m.group(1))}"', line)
            elif stripped:
                line = local(stripped)
            out.append(line)
        return "\n".join(out) + "\n"

    async def close(self) -> None:
        await self.client.aclose()


class Converter:
    """Converts four-second preview segments on demand and keeps the recent ones."""

    def __init__(self) -> None:
        self._locks: dict[Path, threading.Lock] = {}
        self._guard = threading.Lock()
        self._slots = threading.Semaphore(3)

    @staticmethod
    def lengths(duration: float) -> list[float]:
        """Segment lengths. A tiny leftover joins the last segment, since it may not contain a single frame."""
        count = max(1, math.ceil((duration - 0.5) / SEGMENT))
        return [SEGMENT] * (count - 1) + [duration - (count - 1) * SEGMENT]

    @classmethod
    def playlist(cls, duration: float) -> str:
        pieces = cls.lengths(duration)
        lines = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{math.ceil(max(pieces))}",
                 "#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-MEDIA-SEQUENCE:0", "#EXT-X-INDEPENDENT-SEGMENTS"]
        for i, length in enumerate(pieces):
            lines += [f"#EXTINF:{length:.3f},", f"{i}.ts"]
        return "\n".join([*lines, "#EXT-X-ENDLIST", ""])

    def segment(self, folder: Path, inputs: list[StreamInput], index: int, duration: float) -> Path:
        pieces = self.lengths(duration)
        if index >= len(pieces):
            raise UpstreamError(404)
        out = folder / f"{index}.ts"
        with self._guard:
            lock = self._locks.setdefault(out, threading.Lock())
        with lock:
            if out.exists():
                out.touch()
                return out
            folder.mkdir(parents=True, exist_ok=True)
            start = index * SEGMENT
            length = pieces[index]
            args: list[str] = []
            for item in inputs:
                args += item.args(start)
            video = next(i for i, item in enumerate(inputs) if item.has_video)
            audio = next((i for i, item in enumerate(inputs) if item.has_audio), None)
            maps = ["-map", f"{video}:v:0"] + (["-map", f"{audio}:a:0?"] if audio is not None else [])
            partial = out.with_suffix(".part")
            with self._slots:
                run([*args, "-t", f"{length:.3f}", *maps, "-vf", f"{tone_map(inputs)}scale=-2:'min(ih,480)',format=yuv420p",
                     "-c:v", "libx264", "-preset", "ultrafast", "-crf", "27", "-bf", "0", "-g", "60",
                     "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000",
                     "-output_ts_offset", f"{start:.3f}", "-muxdelay", "0", "-muxpreload", "0", "-f", "mpegts",
                     str(partial)])
            partial.replace(out)
        self._trim(folder)
        return out

    def _trim(self, folder: Path) -> None:
        files = sorted(folder.glob("*.ts"), key=lambda f: f.stat().st_mtime)
        for old in files[:-KEEP_SEGMENTS]:
            old.unlink(missing_ok=True)
            with self._guard:
                self._locks.pop(old, None)
