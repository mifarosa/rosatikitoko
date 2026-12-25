"""Waveform peaks and loudness curves."""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable

import numpy as np

from .ffmpeg import Cancelled, FFmpegError, _popen_flags, ffmpeg_exe
from .section import StreamInput

RATE = 8000


def rms(sound: np.ndarray, per_second: int) -> np.ndarray:
    """Level of each bucket of mono sound at RATE. A leftover shorter than one bucket is dropped."""
    bucket = RATE // per_second
    return np.sqrt((sound[: len(sound) // bucket * bucket].reshape(-1, bucket) ** 2).mean(axis=1))


def peaks(source: StreamInput, per_second: int, *, duration: float = 0.0, on_progress: Callable[[float], None] | None = None,
          cancel: threading.Event | None = None) -> np.ndarray:
    """RMS level per bucket as float32, streamed so hours of audio stay cheap."""
    cmd = [ffmpeg_exe(), "-v", "error", "-nostdin", *source.args(0), "-vn", "-map", "0:a:0?", "-ac", "1",
           "-af", f"aresample={RATE}:async=1:first_pts=0", "-f", "s16le", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **_popen_flags())
    bucket = RATE // per_second
    size = bucket * 2 * per_second * 10
    out, rest, seen = [], b"", 0
    try:
        while chunk := proc.stdout.read(size):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            data = rest + chunk
            usable = len(data) // (bucket * 2) * (bucket * 2)
            rest = data[usable:]
            out.append(rms(np.frombuffer(data[:usable], "<i2").astype(np.float32) / 32768, per_second))
            seen += usable
            if on_progress and duration:
                on_progress(min(seen / 2 / RATE / duration, 1.0))
        code = proc.wait()
    finally:
        proc.kill()
        proc.wait()
    if not out and code:
        raise FFmpegError("Videonun sesi okunamadı. İnternetini kontrol edip tekrar dene." if source.remote
                          else "Videonun sesi okunamadı.")
    return np.concatenate(out) if out else np.zeros(0, np.float32)


def bridge(levels: np.ndarray, reach: int = 100) -> np.ndarray:
    """Fill stretches nobody listened to (NaN) with the level around them, so they look neither loud nor silent."""
    gap = np.isnan(levels)
    if not gap.any():
        return levels
    if gap.all():
        return np.zeros_like(levels)
    heard = np.flatnonzero(np.diff(np.concatenate([[True], gap, [True]]).astype(int))).reshape(-1, 2)
    level = [m for a, b in heard for m in (levels[a: min(a + reach, b)].mean(), levels[max(a, b - reach): b].mean())]
    out, where = levels.copy(), np.flatnonzero(gap)
    out[where] = np.interp(where, heard.ravel(), level)
    return out


def as_bytes(levels: np.ndarray, top: float = 0.0) -> bytes:
    """Compress levels to 0..255 with a curve that keeps quiet speech visible. `top` is the level drawn at full height."""
    if not len(levels):
        return b""
    return (np.clip(levels / (top or loudest(levels)), 0, 1) ** 0.6 * 255).astype(np.uint8).tobytes()


def loudest(levels: np.ndarray) -> float:
    known = levels[~np.isnan(levels)]
    return float(np.percentile(known, 99.5)) or 1.0 if len(known) else 1.0
