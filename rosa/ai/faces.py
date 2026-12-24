"""Face detection, a steady virtual camera and webcam box suggestions."""

from __future__ import annotations

import functools
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..config import ASSETS_DIR
from ..media.ffmpeg import Cancelled, _popen_flags, ffmpeg_exe

SAMPLE_FPS = 5
NET_W = 640
SHOT_FPS = 15


@functools.lru_cache(maxsize=1)
def _session():
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.log_severity_level = 3
    return ort.InferenceSession(str(ASSETS_DIR / "models" / "centerface.onnx"), options,
                                providers=["CPUExecutionProvider"])


def detect(image: np.ndarray, threshold: float = 0.45) -> np.ndarray:
    """Faces as rows of x1, y1, x2, y2, score for an RGB image whose sides are multiples of 32."""
    h, w = image.shape[:2]
    blob = image.transpose(2, 0, 1)[None].astype(np.float32)
    heat, scale, offset, _ = _session().run(None, {"input.1": blob})
    rows, cols = np.where(heat[0, 0] > threshold)
    if not len(rows):
        return np.zeros((0, 5), np.float32)
    bh = np.exp(scale[0, 0, rows, cols]) * 4
    bw = np.exp(scale[0, 1, rows, cols]) * 4
    cy = (rows + offset[0, 0, rows, cols] + 0.5) * 4
    cx = (cols + offset[0, 1, rows, cols] + 0.5) * 4
    boxes = np.stack([np.clip(cx - bw / 2, 0, w), np.clip(cy - bh / 2, 0, h), np.clip(cx + bw / 2, 0, w),
                      np.clip(cy + bh / 2, 0, h), heat[0, 0, rows, cols]], axis=1)
    return _nms(boxes)


def _nms(boxes: np.ndarray, limit: float = 0.3) -> np.ndarray:
    keep, order = [], boxes[:, 4].argsort()[::-1]
    area = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
    while len(order):
        i, order = order[0], order[1:]
        keep.append(i)
        iw = np.minimum(boxes[i, 2], boxes[order, 2]) - np.maximum(boxes[i, 0], boxes[order, 0])
        ih = np.minimum(boxes[i, 3], boxes[order, 3]) - np.maximum(boxes[i, 1], boxes[order, 1])
        inter = np.clip(iw, 0, None) * np.clip(ih, 0, None)
        order = order[inter / (area[i] + area[order] - inter + 1e-6) < limit]
    return boxes[keep]


def _frames(source: Path, vf: str, shape: tuple[int, ...], cancel: threading.Event | None):
    pix = "rgb24" if len(shape) == 3 else "gray"
    cmd = [ffmpeg_exe(), "-v", "error", "-nostdin", "-i", str(source), "-an", "-vf", vf,
           "-pix_fmt", pix, "-f", "rawvideo", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **_popen_flags())
    size = int(np.prod(shape))
    try:
        while len(raw := proc.stdout.read(size)) == size:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            yield np.frombuffer(raw, np.uint8).reshape(shape)
    finally:
        proc.kill()
        proc.wait()


def shot_changes(source: Path, cancel: threading.Event | None = None) -> list[float]:
    """Times of hard cuts, found on tiny grayscale frames."""
    previous, cuts = None, []
    for i, frame in enumerate(_frames(source, f"fps={SHOT_FPS},scale=64:36", (36, 64), cancel)):
        current = frame.astype(np.int16)
        if previous is not None and np.abs(current - previous).mean() > 28:
            t = i / SHOT_FPS
            if not cuts or t - cuts[-1] > 0.4:
                cuts.append(t)
        previous = current
    return cuts


def _tracks(samples: list[tuple[float, np.ndarray]]) -> list[list[tuple[float, np.ndarray]]]:
    """Link detections of neighbouring samples into tracks by centre distance."""
    tracks: list[list[tuple[float, np.ndarray]]] = []
    for t, faces in samples:
        for face in sorted(faces, key=lambda f: -f[4]):
            centre, size = (face[:2] + face[2:4]) / 2, max(face[2] - face[0], 0.01)
            best = None
            for track in tracks:
                last_t, last = track[-1]
                if last_t == t or t - last_t > 1.5:
                    continue
                gap = np.abs((last[:2] + last[2:4]) / 2 - centre).max() / size
                if gap < 1.2 and (best is None or gap < best[0]):
                    best = (gap, track)
            if best:
                best[1].append((t, face))
            else:
                tracks.append([(t, face)])
    return tracks


def camera_path(samples: list[tuple[float, np.ndarray]], cuts: list[float], end: float) -> list[dict]:
    """Keyframes that behave like a camera operator: hold still, then glide when the face really moves."""
    path: list[dict] = []
    edges = [0.0, *cuts, end]
    for a, b in zip(edges, edges[1:]):
        shot = [(t, f) for t, f in samples if a <= t < b]
        tracks = _tracks(shot)
        if not tracks:
            x = path[-1]["x"] if path else 0.5
            path += [{"t": a, "x": x}, {"t": b, "x": x}]
            continue
        # Big faces that stay on screen win over people passing by.
        main = max(tracks, key=lambda tr: sum((f[3] - f[1]) * f[4] for _, f in tr))
        times = [t for t, _ in main]
        xs = np.array([(f[0] + f[2]) / 2 for _, f in main])
        smooth = np.array([np.median(xs[max(0, i - 2): i + 3]) for i in range(len(xs))])
        hold = float(np.median(smooth[:5]))
        path.append({"t": a, "x": hold})
        i = 0
        while i < len(smooth):
            if abs(smooth[i] - hold) > 0.055:
                target = float(np.median(smooth[i: i + 4]))
                begin = max(times[i] - 0.25, path[-1]["t"])
                finish = min(begin + 0.7, b)
                path += [{"t": begin, "x": hold}, {"t": finish, "x": target}]
                hold = target
                while i < len(smooth) and times[i] < finish:
                    i += 1
                continue
            i += 1
        path.append({"t": b, "x": hold})
    return [{"t": round(p["t"], 3), "x": round(p["x"], 4)} for p in path]


def suggest_cam(samples: list[tuple[float, np.ndarray]], aspect: float) -> dict | None:
    """Find a small face that stays put, the signature of a streamer's webcam box."""
    if not samples:
        return None
    best = None
    for track in _tracks(samples):
        if len(track) < max(3, 0.3 * len(samples)):
            continue
        boxes = np.array([f[:4] for _, f in track])
        centre = (boxes[:, :2] + boxes[:, 2:]) / 2
        height = float(np.median(boxes[:, 3] - boxes[:, 1]))
        if height < 0.35 and centre.std(axis=0).max() < 0.05:
            score = len(track) * height
            if best is None or score > best[0]:
                best = (score, np.median(boxes, axis=0))
    if best is None:
        return None
    x1, y1, x2, y2 = (float(v) for v in best[1])
    # Frame the face with room for hair and shoulders. `aspect` is cell width / height.
    face_h = y2 - y1
    h = min(face_h * 2.6, 1.0)
    w = h * aspect * 9 / 16
    if w > 1:
        w, h = 1.0, 16 / 9 / aspect
    x = min(max((x1 + x2) / 2 - w / 2, 0), 1 - w)
    y = min(max((y1 + y2) / 2 - h * 0.45, 0), 1 - h)
    return {"x": round(x, 4), "y": round(y, 4), "w": round(w, 4)}


def analyse(source: Path, width: int, height: int, duration: float, *, cam_aspect: float = 1080 / 690,
            on_progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None) -> dict:
    """Return the camera path and a webcam suggestion for a working copy."""
    net_h = max(64, round(NET_W * height / width / 32) * 32)
    samples: list[tuple[float, np.ndarray]] = []
    for i, frame in enumerate(_frames(source, f"fps={SAMPLE_FPS},scale={NET_W}:{net_h}", (net_h, NET_W, 3), cancel)):
        found = detect(frame)
        found[:, [0, 2]] /= NET_W
        found[:, [1, 3]] /= net_h
        samples.append((i / SAMPLE_FPS, found))
        if on_progress and duration:
            on_progress(min(i / SAMPLE_FPS / duration, 1.0) * 0.8)
    seen = sum(1 for _, f in samples if len(f))
    cuts = shot_changes(source, cancel) if seen else []
    return {
        "path": camera_path(samples, cuts, duration) if seen else [],
        "cam": suggest_cam(samples, cam_aspect),
        "coverage": round(seen / len(samples), 3) if samples else 0.0,
    }
