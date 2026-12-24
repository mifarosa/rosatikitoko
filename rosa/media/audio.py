"""Waveform peaks and loudness curves."""

from __future__ import annotations

import subprocess
import threading
from collections.abc import Callable

import numpy as np

from .ffmpeg import Cancelled, _popen_flags, ffmpeg_exe
from .section import StreamInput

RATE = 8000


def peaks(source: StreamInput, per_second: int, *, duration: float = 0.0, on_progress: Callable[[float], None] | None = None,
          cancel: threading.Event | None = None) -> np.ndarray:
    """RMS level per bucket as float32, streamed so hours of audio stay cheap."""
    cmd = [ffmpeg_exe(), "-v", "error", "-nostdin", *source.args(0), "-vn", "-map", "0:a:0?", "-ac", "1",
           "-ar", str(RATE), "-f", "s16le", "pipe:1"]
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
            block = np.frombuffer(data[:usable], "<i2").astype(np.float32).reshape(-1, bucket) / 32768
            out.append(np.sqrt((block**2).mean(axis=1)))
            seen += usable
            if on_progress and duration:
                on_progress(min(seen / 2 / RATE / duration, 1.0))
    finally:
        proc.kill()
        proc.wait()
    return np.concatenate(out) if out else np.zeros(0, np.float32)


def as_bytes(levels: np.ndarray) -> bytes:
    """Compress levels to 0..255 with a curve that keeps quiet speech visible."""
    if not len(levels):
        return b""
    top = float(np.percentile(levels, 99.5)) or 1.0
    return (np.clip(levels / top, 0, 1) ** 0.6 * 255).astype(np.uint8).tobytes()
