"""Cuts a short working copy out of a long local file or a remote stream.

The working copy has a constant frame rate, frequent keyframes and always one audio track, so the
editor can seek instantly and the renderer never deals with source quirks.
"""

from __future__ import annotations

import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path

from .ffmpeg import length_in, run, splits_requests
from .probe import MediaInfo, probe

# Name every colour property, so no player or later step has to guess.
TAGS = "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709"
PADDING = 8.0  # Extra seconds on both sides so trims can be nudged without fetching again.


@dataclass
class StreamInput:
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    has_video: bool = True
    has_audio: bool = True
    height: int = 0
    hdr: bool = False
    hls: bool = False
    request_size: int = 0  # The longest answer the server sends at full speed, when it has such a limit.
    begins: float = 0.0  # Where on the source's clock this input starts.
    jumps: bool = False  # Its timestamps jump somewhere although the picture carries on.

    @property
    def remote(self) -> bool:
        return self.url.startswith(("http://", "https://"))

    def args(self, start: float) -> list[str]:
        out: list[str] = []
        if self.remote:
            headers = dict(self.headers)
            agent = headers.pop("User-Agent", None)
            if agent:
                out += ["-user_agent", agent]
            if headers:
                out += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
            out += ["-rw_timeout", "20000000", "-reconnect", "1", "-reconnect_streamed", "1",
                    "-reconnect_delay_max", "5"]
            if self.request_size and splits_requests():
                out += ["-request_size", str(self.request_size), "-multiple_requests", "1"]
        elif self.hls:
            out += ["-allowed_extensions", "ALL"]
        if self.jumps:
            out += ["-dts_delta_threshold", "1"]
        if self.has_video and self.height >= 720:
            # Only a default for files that do not say: players read untagged HD as BT.709, ffmpeg as BT.601.
            out += ["-colorspace", "bt709"]
        if start > self.begins:  # Even a seek to zero fails on servers that only send whole files.
            out += ["-ss", f"{start - self.begins:.3f}"]
        return [*out, "-i", self.url]


def padded_range(start: float, end: float, duration: float) -> tuple[float, float]:
    last = end + PADDING
    return max(0.0, start - PADDING), min(last, duration) if duration else last


def glimpse(source: StreamInput) -> MediaInfo:
    """What a remote stream contains, read from a copy of its first moment."""
    with tempfile.TemporaryDirectory(prefix="rosa-") as folder:
        sample = Path(folder) / "ilk.mkv"
        log = run([*source.args(0), "-t", "0.5", "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy", str(sample)])
        return replace(probe(sample), duration=length_in(log))


def tone_map(inputs: list[StreamInput]) -> str:
    if not any(item.hdr for item in inputs):
        return ""
    return ("zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=mobius:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv,")


def extract(
    inputs: list[StreamInput], start: float, end: float, out: Path, *, fps: Fraction, max_height: int,
    on_progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None,
) -> None:
    length = end - start
    args: list[str] = []
    video = audio = None
    for i, item in enumerate(inputs):
        args += item.args(start)
        if item.has_video and video is None:
            video = i
        if item.has_audio and audio is None:
            audio = i
    if video is None:
        raise ValueError("Bu kaynakta görüntü yok.")
    if audio is None:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        audio = len(inputs)
    gop = max(1, round(float(fps) / 2))
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(out.stem + ".part.mp4")
    try:
        run(
            [
                *args, "-t", f"{length:.3f}", "-map", f"{video}:v:0", "-map", f"{audio}:a:0",
                "-vf", f"{tone_map(inputs)}scale=-2:'min(ih,{max_height})':flags=bicubic:out_color_matrix=bt709:out_range=tv,"
                       f"fps={fps}:start_time=0,format=yuv420p,setsar=1,{TAGS}",
                "-af", "aresample=48000:async=1:first_pts=0",
                "-c:v", "libx264", "-preset", "superfast", "-crf", "18", "-g", str(gop), "-bf", "2",
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-c:a", "aac", "-b:a", "256k", "-ac", "2", "-map_metadata", "-1", "-sn", "-dn",
                "-movflags", "+faststart", str(partial),
            ],
            duration=length, on_progress=on_progress, cancel=cancel,
        )
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
