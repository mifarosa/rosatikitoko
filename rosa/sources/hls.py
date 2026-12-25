"""Reads HLS streams piece by piece, on the clock the player shows.

When a broadcast drops and comes back, its own timestamps jump, but the playlist, and with it the player, simply
carries on. ffmpeg follows the timestamps, so after such a jump it would cut seconds beside the chosen spot. Everything
here counts in playlist time and hands ffmpeg only the pieces it needs.
"""

from __future__ import annotations

import contextlib
import math
import re
import shutil
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urljoin

import httpx

from ..media.ffmpeg import Cancelled
from ..media.section import StreamInput
from .stream import UpstreamError

WORKERS = 6
_ATTRIBUTE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


@dataclass(frozen=True)
class Part:
    """A file on the site, or a range of its bytes."""

    url: str
    span: tuple[int, int] | None = None  # First and last byte.


@dataclass(frozen=True)
class Piece:
    body: Part
    start: float
    length: float
    number: int = 0
    header: Part | None = None  # What an fMP4 piece needs in front of it.
    key: tuple[Part, str] | None = None  # AES-128 key and its IV, for encrypted pieces.
    jump: bool = False  # Its timestamps do not follow on from the piece before.


def pieces(text: str, base: str) -> list[Piece]:
    """Segments of a media playlist, or nothing when it is a list of playlists or uses a protection we do not know."""
    if not text.lstrip("\ufeff \r\n").startswith("#EXTM3U"):
        return []
    ends: dict[str, int] = {}

    def part(uri: str, span: str) -> Part:
        url = urljoin(base, uri)
        if not span:
            return Part(url)
        size, _, first = span.partition("@")
        begin = int(first) if first else ends.get(url, 0)
        ends[url] = begin + int(size)
        return Part(url, (begin, ends[url] - 1))

    out: list[Piece] = []
    at = length = 0.0
    number, span, jump = 0, "", False
    header = key = None
    for line in map(str.strip, text.splitlines()):
        tag, _, value = line.partition(":")
        if tag == "#EXTINF":
            length = float(value.split(",")[0])
        elif tag == "#EXT-X-MEDIA-SEQUENCE":
            number = int(value)
        elif tag == "#EXT-X-BYTERANGE":
            span = value
        elif tag == "#EXT-X-DISCONTINUITY":
            jump = True
        elif tag == "#EXT-X-MAP":
            about = {k: v.strip('"') for k, v in _ATTRIBUTE.findall(value)}
            header = part(about["URI"], about.get("BYTERANGE", ""))
        elif tag == "#EXT-X-KEY":
            about = {k: v.strip('"') for k, v in _ATTRIBUTE.findall(value)}
            if about["METHOD"] not in ("NONE", "AES-128"):
                return []
            key = None if about["METHOD"] == "NONE" else (part(about["URI"], ""), about.get("IV", ""))
        elif tag == "#EXT-X-STREAM-INF":
            return []
        elif line and not line.startswith("#"):
            out.append(Piece(part(line, span), at, length, number, header, key, jump))
            at, number, span, jump = at + length, number + 1, "", False
    return out


class Reader:
    """Downloads parts of one stream, from several threads at once. Short hiccups are retried."""

    def __init__(self, source: StreamInput, cancel: threading.Event | None = None):
        self.source = source
        self.cancel = cancel or threading.Event()
        headers = {k: v for k, v in source.headers.items() if k.lower() not in ("host", "accept-encoding")}
        self.client = httpx.Client(headers=headers, follow_redirects=True, timeout=30,
                                   limits=httpx.Limits(max_connections=WORKERS))

    def __enter__(self) -> Reader:
        return self

    def __exit__(self, *_) -> None:
        self.client.close()

    def _read(self, part: Part) -> tuple[bytes, str]:
        headers = {"Range": f"bytes={part.span[0]}-{part.span[1]}"} if part.span else {}
        for pause in (0.5, 2.0, 0.0):
            try:
                with self.client.stream("GET", part.url, headers=headers) as reply:
                    if reply.status_code < 400:
                        data = bytearray()
                        for chunk in reply.iter_bytes():
                            if self.cancel.is_set():
                                raise Cancelled()
                            data += chunk
                        if part.span and reply.status_code == 200:  # The server ignored the range.
                            data = data[part.span[0]: part.span[1] + 1]
                        return bytes(data), str(reply.url)
                    problem = UpstreamError(reply.status_code)
            except httpx.HTTPError as exc:
                problem = UpstreamError()
                problem.__cause__ = exc
            if not pause or problem.status in (401, 403, 404, 410):
                raise problem
            if self.cancel.wait(pause):
                raise Cancelled()
        raise AssertionError("unreachable")

    def get(self, part: Part) -> bytes:
        return self._read(part)[0]

    def pieces(self) -> list[Piece]:
        data, address = self._read(Part(self.source.url))
        return pieces(data.decode("utf-8", "replace"), address)


def window(source: StreamInput, start: float, end: float, folder: Path, *,
           on_progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None) -> StreamInput:
    """A local copy of just the pieces that cover a range. It knows where on the source's clock it begins."""
    with Reader(source, cancel) as reader:
        todo = [p for p in reader.pieces() if p.start < end and p.start + p.length > start]
        if not todo:
            return source
        folder.mkdir(parents=True, exist_ok=True)
        names = {p.body: f"{i}.ts" for i, p in enumerate(todo)}
        extras = [part for p in todo for part in (p.header, p.key and p.key[0]) if part]
        names |= {part: f"ek{i}.ts" for i, part in enumerate(dict.fromkeys(extras))}

        def save(part: Part) -> None:
            (folder / names[part]).write_bytes(reader.get(part))

        with ThreadPoolExecutor(WORKERS) as pool:
            running = {pool.submit(save, part) for part in names}
            try:
                while running:
                    finished, running = wait(running, return_when=FIRST_COMPLETED)
                    for future in finished:
                        future.result()
                    if on_progress:
                        on_progress(1 - len(running) / len(names))
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                raise

    lines = ["#EXTM3U", "#EXT-X-VERSION:7", f"#EXT-X-TARGETDURATION:{math.ceil(max(p.length for p in todo))}",
             f"#EXT-X-MEDIA-SEQUENCE:{todo[0].number}", "#EXT-X-PLAYLIST-TYPE:VOD"]
    header = key = None
    for piece in todo:
        if piece.key != key:
            key = piece.key
            iv = f",IV={key[1]}" if key and key[1] else ""
            lines.append(f'#EXT-X-KEY:METHOD=AES-128,URI="{names[key[0]]}"{iv}' if key else "#EXT-X-KEY:METHOD=NONE")
        if piece.header != header:
            header = piece.header
            lines.append(f'#EXT-X-MAP:URI="{names[header]}"')
        lines += [f"#EXTINF:{piece.length:.6f},", names[piece.body]]
    listing = folder / "liste.m3u8"
    listing.write_text("\n".join([*lines, "#EXT-X-ENDLIST", ""]), "utf-8")
    return replace(source, url=str(listing), headers={}, begins=todo[0].start, jumps=any(p.jump for p in todo[1:]))


@contextlib.contextmanager
def nearby(inputs: list[StreamInput], start: float, end: float, folder: Path, *, on_progress: Callable[[float], None],
           cancel: threading.Event | None = None) -> Iterator[list[StreamInput]]:
    """The same inputs with every HLS stream swapped for a local window, which is deleted again afterwards."""
    far = [i for i, item in enumerate(inputs) if item.hls and item.remote]
    out = list(inputs)
    try:
        for n, i in enumerate(far):
            out[i] = window(inputs[i], start, end, folder / str(n), cancel=cancel,
                            on_progress=lambda p, n=n: on_progress((n + p) / len(far)))
        yield out
    finally:
        shutil.rmtree(folder, ignore_errors=True)
