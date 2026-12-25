"""Finds a capable ffmpeg and runs it with progress and cancellation."""

from __future__ import annotations

import functools
import re
import shutil
import subprocess
import threading
from collections import deque
from collections.abc import Callable, Sequence
from pathlib import Path

REQUIRED_FILTERS = ("ass", "loudnorm", "gblur", "sendcmd")


class FFmpegError(RuntimeError):
    def __init__(self, message: str, log: str = ""):
        super().__init__(message)
        self.log = log


class Cancelled(Exception):
    """Raised when the user cancels a job."""


def _popen_flags() -> dict:
    # Do not flash a console window on Windows.
    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return {"creationflags": flag} if flag else {}


def _output(exe: str, *args: str) -> str:
    try:
        done = subprocess.run([exe, "-hide_banner", *args], capture_output=True, timeout=30, **_popen_flags())
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout.decode("utf-8", "replace")


def _is_capable(exe: str) -> bool:
    filters = {line.split()[1] for line in _output(exe, "-filters").splitlines() if len(line.split()) > 2}
    return all(name in filters for name in REQUIRED_FILTERS) and " libx264 " in _output(exe, "-encoders")


@functools.lru_cache(maxsize=1)
def ffmpeg_exe() -> str:
    """Prefer the bundled build: some system builds ship without libass."""
    candidates: list[str] = []
    try:
        import imageio_ffmpeg

        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except (ImportError, RuntimeError):
        pass
    system = shutil.which("ffmpeg")
    if system:
        candidates.append(system)
    for exe in candidates:
        if _is_capable(exe):
            return exe
    raise FFmpegError("Altyazı basabilen bir ffmpeg bulunamadı. Uygulamayı yeniden kurmayı dene.")


@functools.lru_cache(maxsize=1)
def pick_h264_encoder() -> str:
    """Return the fastest H.264 encoder that really works on this machine."""
    listed = _output(ffmpeg_exe(), "-encoders")
    for name in ("h264_videotoolbox", "h264_nvenc", "h264_qsv", "h264_amf"):
        if f" {name} " not in listed:
            continue
        # Being listed only means compiled in; encode a few frames to see if the hardware is there.
        probe = subprocess.run(
            [ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", "color=s=640x360:r=30:d=0.2",
             "-pix_fmt", "yuv420p", "-c:v", name, "-f", "null", "-"],
            capture_output=True, timeout=30, **_popen_flags(),
        )
        if probe.returncode == 0:
            return name
    return "libx264"


@functools.lru_cache(maxsize=1)
def splits_requests() -> bool:
    """Whether this ffmpeg can read a remote file in many short requests."""
    return "-request_size " in _output(ffmpeg_exe(), "-h", "protocol=https")


def _friendly(log: str) -> str:
    low = log.lower()
    if "403" in low and "forbidden" in low:
        return "Site bağlantıyı reddetti (403). Linki yeniden aç ya da biraz sonra tekrar dene."
    if "no space left" in low:
        return "Diskte yer kalmadı."
    if "connection" in low and ("timed out" in low or "refused" in low or "reset" in low):
        return "Bağlantı koptu. İnternetini kontrol edip tekrar dene."
    if "moov atom not found" in low or "invalid data found" in low:
        return "Video dosyası bozuk ya da yarım inmiş."
    last = next((ln.strip() for ln in reversed(log.splitlines()) if ln.strip()), "")
    return f"ffmpeg işlemi tamamlayamadı: {last[:200]}" if last else "ffmpeg işlemi tamamlayamadı."


def run(
    args: Sequence[str],
    *,
    duration: float | None = None,
    on_progress: Callable[[float], None] | None = None,
    cancel: threading.Event | None = None,
    cwd: Path | None = None,
) -> str:
    """Run ffmpeg to completion and return its log. Progress is reported as 0..1 of `duration`."""
    cmd = [ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, cwd=cwd, **_popen_flags()
    )
    log: deque[str] = deque(maxlen=400)

    def drain() -> None:
        for raw in proc.stderr:
            log.append(raw.decode("utf-8", "replace").rstrip())

    def watch() -> None:
        while proc.poll() is None:
            if cancel.wait(0.2):
                proc.kill()
                return

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    if cancel is not None:
        threading.Thread(target=watch, daemon=True).start()
    for raw in proc.stdout:
        key, _, value = raw.decode("ascii", "replace").strip().partition("=")
        if key == "out_time_us" and duration and on_progress and value.lstrip("-").isdigit():
            on_progress(min(max(int(value) / 1e6 / duration, 0.0), 1.0))
    proc.wait()
    reader.join(timeout=5)
    text = "\n".join(log)
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if proc.returncode != 0:
        raise FFmpegError(_friendly(text), text)
    return text


def measure(args: Sequence[str]) -> float:
    """Length in seconds of an input ffmpeg can open, or 0 when it does not say."""
    try:
        done = subprocess.run([ffmpeg_exe(), "-hide_banner", "-nostdin", *args], capture_output=True, timeout=40,
                              **_popen_flags())
    except subprocess.TimeoutExpired:
        return 0.0
    return length_in(done.stderr.decode("utf-8", "replace"))


def length_in(log: str) -> float:
    """Length in seconds of the first input in an ffmpeg log, or 0."""
    found = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", log)
    return int(found[1]) * 3600 + int(found[2]) * 60 + float(found[3]) if found else 0.0


def read_pcm(path: str | Path, *, start: float = 0.0, duration: float | None = None, rate: int = 48000,
             channels: int = 2, cancel: threading.Event | None = None):
    """Decode audio to a float32 numpy array shaped (samples, channels)."""
    import numpy as np

    cmd = [ffmpeg_exe(), "-v", "error", "-nostdin", "-ss", f"{start:.6f}", "-i", str(path)]
    if duration is not None:
        cmd += ["-t", f"{duration:.6f}"]
    # Gaps in a recording are filled, so every sample stays at its own time.
    cmd += ["-vn", "-map", "0:a:0?", "-ac", str(channels), "-af", f"aresample={rate}:async=1:first_pts=0",
            "-f", "f32le", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **_popen_flags())
    chunks = []
    while chunk := proc.stdout.read(1 << 20):
        if cancel is not None and cancel.is_set():
            proc.kill()
            raise Cancelled()
        chunks.append(chunk)
    proc.wait()
    data = np.frombuffer(b"".join(chunks), dtype="<f4")
    return data[: len(data) // channels * channels].reshape(-1, channels)
