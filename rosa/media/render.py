"""Renders the final 1080x1920 TikTok video."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..captions.ass import build_script
from ..captions.fonts import DEFAULT_FONT, FONTS
from ..captions.text import flagged
from ..config import FONTS_DIR
from ..timeline import Timeline
from . import framing
from .ffmpeg import Cancelled, FFmpegError, pick_h264_encoder, read_pcm, run
from .section import TAGS

RATE = 48000
W, H = framing.WIDTH, framing.HEIGHT


def clip_timeline(edit: dict, fps: float) -> Timeline:
    return Timeline.build(edit["in"], edit["out"], edit["cuts"], fps, edit["speed"])


def _fade_edges(piece: np.ndarray, ms: float = 6) -> np.ndarray:
    n = min(int(RATE * ms / 1000), len(piece) // 2)
    if n:
        ramp = np.linspace(0, 1, n, dtype=np.float32)[:, None]
        piece[:n] *= ramp
        piece[-n:] *= ramp[::-1]
    return piece


def mix_audio(source: Path, timeline: Timeline, edit: dict, words: list[dict], lang: str,
              cancel: threading.Event | None = None) -> np.ndarray:
    """Cut the audio on the exact frame grid and censor flagged words. Speed is applied later."""
    start, stop = timeline.seconds[0][0], timeline.seconds[-1][1]
    pcm = read_pcm(source, start=start, duration=stop - start, rate=RATE, cancel=cancel).copy()
    want = round((stop - start) * RATE)
    if len(pcm) < want:
        pcm = np.vstack([pcm, np.zeros((want - len(pcm), 2), np.float32)])
    censor = edit["audio"]["censor"]
    if censor != "off":
        for word in words:
            if not flagged(word, lang):
                continue
            a = max(0, int((word["s"] - start - 0.03) * RATE))
            b = min(len(pcm), int((word["e"] - start + 0.03) * RATE))
            if b <= a:
                continue
            pcm[a:b] = 0
            if censor == "bleep":
                tone = 0.18 * np.sin(2 * np.pi * 1000 * np.arange(b - a) / RATE).astype(np.float32)
                pcm[a:b] = _fade_edges(np.repeat(tone[:, None], 2, axis=1))
    pieces = []
    for a, b in timeline.seconds:
        piece = pcm[round((a - start) * RATE): round((b - start) * RATE)].copy()
        pieces.append(_fade_edges(piece))
    return np.vstack(pieces) * (10 ** (edit["audio"]["gain"] / 20))


def _loudness_filter(raw: Path, tempo: str, cancel: threading.Event | None) -> str:
    """Two-pass loudness: measure first, then apply a transparent linear correction."""
    target = "I=-14:TP=-1.5:LRA=11"
    log = run(["-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", raw.name,
               "-af", f"{tempo}loudnorm={target}:print_format=json", "-f", "null", "-"], cwd=raw.parent, cancel=cancel)
    found = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", log)
    if not found:
        return ""
    m = json.loads(found.group(0))
    if "inf" in m["input_i"] or float(m["input_i"]) < -60:
        return ""  # Practically silent: boosting it would only raise noise.
    return (f"loudnorm={target}:linear=true:measured_I={m['input_i']}:measured_TP={m['input_tp']}"
            f":measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']},"
            f"aresample={RATE},")


def _track_commands(path: list[dict], timeline: Timeline, crop_w: int, src_w: int, scale: float) -> str:
    """Per-frame crop positions, keyed by the time of each frame after cutting."""
    lines, n, last = [], 0, None
    for a, b in timeline.ranges:
        for frame in range(a, b):
            centre = framing.track_x(path, frame / timeline.fps) * src_w * scale
            x = round(min(max(centre - crop_w / 2, 0), src_w * scale - crop_w))
            if x != last:
                # Aim slightly before the frame so rounding never delays the move by one frame.
                lines.append(f"{max(0, (n - 0.5) / timeline.fps):.5f} crop x {x};")
                last = x
            n += 1
    return "\n".join(lines)


def video_graph(edit: dict, media: dict, timeline: Timeline, faces: list[dict], work: Path) -> str:
    """Filter graph from the cut source frames to the framed 1080x1920 picture, labelled [framed]."""
    sw, sh = media["width"], media["height"]
    first = timeline.ranges[0][0]
    keep = "+".join(f"between(n,{a - first},{b - first - 1})" for a, b in timeline.ranges)
    head = f"[0:v]select='{keep}',setpts=N/({media['fps']})/TB"
    layout = edit["layout"]
    mode = layout["mode"]
    if mode == "split":
        spec = layout["split"]
        cam_h, game_h = framing.split_cells(spec["ratio"])
        cw, ch, cx, cy = framing.cam_rect(sw, sh, spec["cam"], cam_h).even(sw, sh)
        game = spec["game"]
        gw, gh, gx, gy = framing.cover(sw, sh, W, game_h, game["x"], game["y"], game["zoom"]).even(sw, sh)
        order = "[cam][game]" if spec["cam_first"] else "[game][cam]"
        return (
            f"{head},split[c0][g0];"
            f"[c0]crop={cw}:{ch}:{cx}:{cy},scale={W}:{cam_h}:flags=lanczos,setsar=1[cam];"
            f"[g0]crop={gw}:{gh}:{gx}:{gy},scale={W}:{game_h}:flags=lanczos,setsar=1[game];"
            f"{order}vstack=inputs=2[framed]"
        )
    if mode == "fit":
        fw, fh = framing.fit_size(sw, sh, layout["fit"]["zoom"])
        front = f"scale={fw}:{fh}:flags=lanczos,crop='min(iw,{W})':'min(ih,{H})',setsar=1"
        if layout["fit"]["bg"] == "black":
            return f"{head},{front},pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black[framed]"
        return (
            f"{head},split[b0][f0];"
            f"[b0]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,gblur=sigma=14,"
            f"eq=brightness=-0.12:saturation=1.15,scale={W}:{H}:flags=bicubic,setsar=1[bg];"
            f"[f0]{front}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2:format=yuv420[framed]"
        )
    fill = layout["fill"]
    if mode == "track" and faces:
        # Scale up first: moving the crop on output pixels keeps slow pans smooth.
        crop = framing.cover(sw, sh, W, H, 0.5, fill["y"], fill["zoom"])
        scale = H / crop.h
        big_w, big_h = round(sw * scale / 2) * 2, round(sh * scale / 2) * 2
        y = round(crop.y * scale)
        (work / "track.cmd").write_text(_track_commands(faces, timeline, W, sw, big_w / sw), "utf-8")
        return (f"{head},scale={big_w}:{big_h}:flags=bicubic,format=yuv444p,sendcmd=f=track.cmd,"
                f"crop={W}:{H}:0:{min(y, big_h - H)}:exact=1,setsar=1[framed]")
    w, h, x, y = framing.cover(sw, sh, W, H, fill["x"], fill["y"], fill["zoom"]).even(sw, sh)
    return f"{head},crop={w}:{h}:{x}:{y},scale={W}:{H}:flags=lanczos,setsar=1[framed]"


def encoder_args(name: str) -> list[str]:
    options = {
        "libx264": ["-preset", "medium", "-crf", "18", "-maxrate", "18M", "-bufsize", "36M"],
        "h264_videotoolbox": ["-b:v", "14M", "-maxrate", "20M", "-bufsize", "28M"],
        "h264_nvenc": ["-preset", "p5", "-rc", "vbr", "-cq", "20", "-b:v", "0", "-maxrate", "20M", "-bufsize", "40M"],
        "h264_qsv": ["-global_quality", "20", "-maxrate", "20M"],
        "h264_amf": ["-quality", "quality", "-rc", "cqp", "-qp_i", "19", "-qp_p", "21"],
    }
    return ["-c:v", name, *options[name], "-profile:v", "high"]


def render(
    source: Path, media: dict, edit: dict, words: list[dict], lang: str, faces: list[dict], out: Path, *,
    encoder: str = "auto", on_progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None,
) -> float:
    """Render the edit and return the length of the finished video in seconds."""
    timeline = clip_timeline(edit, media["fps_exact"])
    total = timeline.duration
    speed = edit["speed"]
    progress = on_progress or (lambda _: None)
    with tempfile.TemporaryDirectory(prefix="rosa-") as tmp:
        work = Path(tmp)
        # Relative names inside the work folder avoid Windows path escaping in filter strings.
        script, _ = build_script(edit, words, lang, timeline, preview=False)
        (work / "captions.ass").write_text(script, "utf-8")
        (work / "fonts").mkdir()
        family = edit["captions"]["font"]
        for file in {FONTS.get(family, FONTS[DEFAULT_FONT]), FONTS["Poppins ExtraBold"], FONTS[DEFAULT_FONT]}:
            shutil.copy(FONTS_DIR / file, work / "fonts" / file)
        raw = work / "audio.raw"
        mix_audio(source, timeline, edit, words, lang, cancel).astype("<f4").tofile(raw)
        tempo = f"atempo={speed:.4f}," if speed != 1 else ""
        loud = _loudness_filter(raw, tempo, cancel) if edit["audio"]["normalize"] else ""
        progress(0.05)
        graph = video_graph(edit, media, timeline, faces, work)
        pace = f"setpts=PTS/{speed:.4f},fps={media['fps']}," if speed != 1 else ""
        graph += (f";[framed]{pace}ass=captions.ass:fontsdir=fonts,format=yuv420p,{TAGS}[v]"
                  f";[1:a]{tempo}{loud}aresample={RATE},apad[a]")
        seek = max(0.0, (timeline.ranges[0][0] - 0.5) / timeline.fps)
        partial = out.with_name(out.stem + ".part.mp4")
        out.parent.mkdir(parents=True, exist_ok=True)

        def encode(name: str) -> None:
            run(
                ["-ss", f"{seek:.6f}", "-i", str(source), "-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", raw.name,
                 "-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-t", f"{total:.6f}", *encoder_args(name),
                 "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                 "-c:a", "aac", "-b:a", "192k", "-map_metadata", "-1", "-movflags", "+faststart", str(partial)],
                duration=total, on_progress=lambda p: progress(0.05 + 0.95 * p), cancel=cancel, cwd=work,
            )

        chosen = pick_h264_encoder() if encoder == "auto" else encoder
        try:
            try:
                encode(chosen)
            except Cancelled:
                raise
            except FFmpegError:
                if chosen == "libx264":
                    raise
                encode("libx264")  # Hardware encoders can fail on busy or odd drivers.
            partial.replace(out)
        finally:
            partial.unlink(missing_ok=True)
    return total
