"""Reads media properties with PyAV, so no separate ffprobe binary is needed."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path

import av

STANDARD_RATES = [Fraction(24000, 1001), Fraction(24), Fraction(25), Fraction(30000, 1001), Fraction(30),
                  Fraction(50), Fraction(60000, 1001), Fraction(60)]


class ProbeError(ValueError):
    pass


@dataclass
class MediaInfo:
    duration: float
    width: int
    height: int
    fps: float
    vcodec: str
    acodec: str | None
    pix_fmt: str
    container: str
    hdr: bool

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def browser_playable(self) -> bool:
        """True when every mainstream browser can play the file as is."""
        return (
            "mp4" in self.container
            and self.vcodec == "h264"
            and self.pix_fmt in ("yuv420p", "yuvj420p")
            and self.acodec in ("aac", "mp3", None)
        )


def standard_rate(fps: float) -> Fraction:
    """Snap a measured frame rate to the closest standard one, capped at 60."""
    if not fps or fps != fps or fps <= 0:
        return Fraction(30)
    if fps < 20:
        return Fraction(24)
    return min(STANDARD_RATES, key=lambda r: abs(float(r) - fps))


def probe(path: str | Path) -> MediaInfo:
    try:
        with av.open(str(path)) as box:
            if not box.streams.video:
                raise ProbeError("Bu dosyada görüntü yok.")
            video = box.streams.video[0]
            audio = box.streams.audio[0] if box.streams.audio else None
            duration = float(box.duration / av.time_base) if box.duration else 0.0
            if not duration and video.duration:
                duration = float(video.duration * video.time_base)
            frame = next(box.decode(video), None)
            if frame is None:
                raise ProbeError("Videodan kare okunamadı.")
            width, height = frame.width, frame.height
            if abs(getattr(frame, "rotation", 0) or 0) % 180 == 90:
                width, height = height, width
            ctx = video.codec_context
            return MediaInfo(
                duration=duration,
                width=width,
                height=height,
                fps=float(video.average_rate or video.guessed_rate or 30),
                vcodec=ctx.name if ctx.name != "libdav1d" else "av1",
                acodec=audio.codec_context.name if audio else None,
                pix_fmt=ctx.pix_fmt or "",
                container=box.format.name,
                # 16 = PQ, 18 = HLG transfer characteristics.
                hdr=int(ctx.color_trc or 0) in (16, 18),
            )
    except ProbeError:
        raise
    except (av.FFmpegError, OSError, ValueError) as exc:
        raise ProbeError("Bu dosya açılamadı. Video dosyası olduğundan emin ol.") from exc
