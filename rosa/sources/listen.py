"""Hears long HLS streams, whose sound usually comes glued to the picture.

The loudness of a five hour broadcast would cost hundreds of megabytes. Pieces spread evenly over the video are enough
to find the loud moments, so that scan stops at a fixed amount of data. Only a full transcription needs every piece.
"""

from __future__ import annotations

import io
import itertools
import math
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import numpy as np

from ..media.audio import RATE, rms
from ..media.ffmpeg import Cancelled
from ..media.section import StreamInput
from .hls import WORKERS, Piece, Reader

BUDGET = 150_000_000
SPEECH_RATE = 16000


def spread(count: int) -> list[int]:
    """Every index once, ordered so that any first part of the list covers the whole range evenly."""
    bits = max(1, (count - 1).bit_length())
    return [i for i in (int(f"{k:0{bits}b}"[::-1], 2) for k in range(1 << bits)) if i < count]


def sound(data: bytes, rate: int) -> tuple[float, np.ndarray]:
    """Mono sound of one piece, and how many seconds after the piece's beginning it sets in."""
    import av

    lead, parts = 0.0, []
    with av.open(io.BytesIO(data)) as box:
        if box.streams.audio:
            mono = av.AudioResampler("flt", "mono", rate)
            for frame in box.decode(audio=0):
                if not parts and frame.time is not None and box.start_time is not None:
                    lead = max(0.0, frame.time - box.start_time / 1e6)
                parts += mono.resample(frame)
            parts += mono.resample(None)
    return lead, np.concatenate([p.to_ndarray()[0] for p in parts]) if parts else np.zeros(0, np.float32)


class _Listener:
    """Fetches and decodes pieces of one stream."""

    def __init__(self, reader: Reader):
        self.reader = reader
        self.pieces = reader.pieces()
        # Encrypted streams and unusual playlists are left to ffmpeg.
        self.able = len(self.pieces) > 1 and not any(p.key for p in self.pieces)
        self._headers = {h: reader.get(h) for h in {p.header for p in self.pieces if self.able} if h}

    def hear(self, piece: Piece, rate: int) -> tuple[int, float, np.ndarray]:
        data = self.reader.get(piece.body)
        return len(data), *sound(self._headers.get(piece.header, b"") + data, rate)


def _stretch(piece: Piece, per_second: int, curve: np.ndarray) -> slice:
    return slice(round(piece.start * per_second), min(round((piece.start + piece.length) * per_second), len(curve)))


def _place(curve: np.ndarray, piece: Piece, mono: np.ndarray, per_second: int) -> None:
    where = _stretch(piece, per_second, curve)
    levels = rms(mono, per_second)[: max(0, where.stop - where.start)]
    curve[where] = 0
    curve[where.start: where.start + len(levels)] = levels


def loudness(source: StreamInput, per_second: int, *, duration: float, budget: int = BUDGET,
             on_progress: Callable[[float], None] | None = None,
             cancel: threading.Event | None = None) -> np.ndarray | None:
    """Same curve as audio.peaks, with NaN where the budget ran out. None when only ffmpeg can read the stream."""
    with Reader(source, cancel) as reader:
        listener = _Listener(reader)
        todo = listener.pieces
        if not listener.able:
            return None
        curve = np.full(math.ceil(duration * per_second), np.nan, np.float32)
        order = iter(spread(len(todo)))
        used = heard = failed = 0
        trouble: BaseException | None = None
        with ThreadPoolExecutor(WORKERS) as pool:
            running: dict = {}
            while True:
                while len(running) < WORKERS * 2 and used < budget and (i := next(order, None)) is not None:
                    running[pool.submit(listener.hear, todo[i], RATE)] = todo[i]
                if not running:
                    break
                finished, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in finished:
                    piece = running.pop(future)
                    if reader.cancel.is_set():
                        pool.shutdown(wait=False, cancel_futures=True)
                        raise Cancelled()
                    if future.exception():  # A few missing pieces do not matter.
                        failed, trouble = failed + 1, future.exception()
                        continue
                    size, _, mono = future.result()
                    used, heard = used + size, heard + 1
                    _place(curve, piece, mono, per_second)
                if failed > WORKERS and failed > heard:
                    pool.shutdown(wait=False, cancel_futures=True)
                    raise trouble
                if on_progress:
                    on_progress(min(max(used / budget, (heard + failed) / len(todo)), 1.0))
    if not heard:
        raise trouble
    return curve


def complete(source: StreamInput, per_second: int, curve: np.ndarray, start: float, end: float) -> None:
    """Listen to the pieces of a stretch that the scan left out, and add them to its curve."""
    with Reader(source) as reader:
        listener = _Listener(reader)
        todo = [p for p in listener.pieces if p.start < end and p.start + p.length > start
                and np.isnan(curve[_stretch(p, per_second, curve)]).any()]
        with ThreadPoolExecutor(WORKERS) as pool:
            running = [(piece, pool.submit(listener.hear, piece, RATE)) for piece in todo]
        for piece, future in running:
            if not future.exception():
                _place(curve, piece, future.result()[2], per_second)
        if todo and all(future.exception() for _, future in running):
            raise running[0][1].exception()


def record(source: StreamInput, out: Path, *, on_progress: Callable[[float], None] | None = None,
           cancel: threading.Event | None = None) -> bool:
    """Save all of the sound as one small file on the player's clock. False when only ffmpeg can read the stream."""
    import av

    with Reader(source, cancel) as reader:
        listener = _Listener(reader)
        todo = listener.pieces
        if not listener.able:
            return False
        end = todo[-1].start + todo[-1].length
        written = failed = 0
        with ThreadPoolExecutor(WORKERS) as pool, av.open(str(out), "w") as box:
            track = box.add_stream("aac", rate=SPEECH_RATE, layout="mono")
            track.codec_context.bit_rate = 64000

            def write(block: np.ndarray) -> None:
                nonlocal written
                if not len(block):
                    return
                frame = av.AudioFrame.from_ndarray(block[None, :].astype(np.float32), format="flt", layout="mono")
                frame.sample_rate, frame.pts = SPEECH_RATE, written
                box.mux(track.encode(frame))
                written += len(block)

            later = iter(todo)
            ahead = deque((p, pool.submit(listener.hear, p, SPEECH_RATE)) for p in itertools.islice(later, WORKERS * 2))
            try:
                while ahead:
                    piece, future = ahead.popleft()
                    if (following := next(later, None)) is not None:
                        ahead.append((following, pool.submit(listener.hear, following, SPEECH_RATE)))
                    if future.exception():
                        if reader.cancel.is_set():
                            raise Cancelled()
                        failed += 1  # Leaves a silence as long as the piece.
                        if failed > max(WORKERS, len(todo) // 20):
                            raise future.exception()
                        continue
                    _, lead, mono = future.result()
                    begin = round((piece.start + lead) * SPEECH_RATE)
                    write(np.zeros(max(0, begin - written), np.float32))
                    write(mono[max(0, written - begin):])
                    if on_progress:
                        on_progress((piece.start + piece.length) / end)
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                raise
            box.mux(track.encode(None))
    return True
