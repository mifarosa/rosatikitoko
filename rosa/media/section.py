"""Cuts a short working copy out of a long local file or a remote stream.

The working copy has a constant frame rate, frequent keyframes and always one audio track, so the
editor can seek instantly and the renderer never deals with source quirks.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from .ffmpeg import run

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
        if self.has_video and self.height >= 720:
            # Only a default for files that do not say: players read untagged HD as BT.709, ffmpeg as BT.601.
            out += ["-colorspace", "bt709"]
        return [*out, "-ss", f"{max(start, 0):.3f}", "-i", self.url]


def padded_range(start: float, end: float, duration: float) -> tuple[float, float]:
    last = end + PADDING
    return max(0.0, start - PADDING), min(last, duration) if duration else last


def tone_map(hdr: bool) -> str:
    if not hdr:
        return ""
    return ("zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=mobius:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv,")


def extract(
    inputs: list[StreamInput], start: float, end: float, out: Path, *, fps: Fraction, max_height: int,
    hdr: bool = False, on_progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None,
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
                "-vf", f"{tone_map(hdr)}scale=-2:'min(ih,{max_height})':flags=bicubic:out_color_matrix=bt709:out_range=tv,"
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
