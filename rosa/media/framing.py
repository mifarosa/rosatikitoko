"""Pure geometry: which source rectangle lands where on the 1080x1920 canvas.

rosa/web/js/framing.js mirrors this file for the live preview. Change both together.
"""

from __future__ import annotations

from dataclasses import dataclass

WIDTH, HEIGHT = 1080, 1920


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    def even(self, max_w: int, max_h: int) -> tuple[int, int, int, int]:
        """Nearest whole, even pixels inside the source; 4:2:0 video cannot crop on odd ones."""
        def near(value: float, low: int, high: int) -> int:
            return max(low, min(round(value / 2) * 2, high // 2 * 2))

        w, h = near(self.w, 2, max_w), near(self.h, 2, max_h)
        return w, h, near(self.x, 0, max_w - w), near(self.y, 0, max_h - h)


def _clamp(v: float, low: float, high: float) -> float:
    return max(low, min(v, high))


def cover(src_w: float, src_h: float, cell_w: float, cell_h: float, x: float, y: float, zoom: float) -> Rect:
    """Largest crop with the cell's aspect ratio; x and y slide it across the leftover space."""
    aspect = cell_w / cell_h
    w, h = (src_h * aspect, src_h) if src_w / src_h > aspect else (src_w, src_w / aspect)
    zoom = _clamp(zoom, 1.0, 4.0)
    w, h = w / zoom, h / zoom
    return Rect((src_w - w) * _clamp(x, 0, 1), (src_h - h) * _clamp(y, 0, 1), w, h)


def split_cells(ratio: float) -> tuple[int, int]:
    """Heights of the camera and game cells."""
    cam = int(HEIGHT * _clamp(ratio, 0.2, 0.7)) // 2 * 2
    return cam, HEIGHT - cam


def cam_rect(src_w: float, src_h: float, cam: dict, cell_h: float) -> Rect:
    """Camera crop from its top-left corner and width; height follows the cell."""
    aspect = WIDTH / cell_h
    w = _clamp(cam["w"], 0.05, 1.0) * src_w
    h = w / aspect
    if h > src_h:
        w, h = src_h * aspect, src_h
    return Rect(_clamp(cam["x"] * src_w, 0, src_w - w), _clamp(cam["y"] * src_h, 0, src_h - h), w, h)


def fit_size(src_w: float, src_h: float, zoom: float) -> tuple[int, int]:
    """Size of the foreground in fit mode, from full width up to covering the canvas."""
    base = min(WIDTH / src_w, HEIGHT / src_h)
    scale = min(base * _clamp(zoom, 1.0, 4.0), max(WIDTH / src_w, HEIGHT / src_h))
    return int(src_w * scale) // 2 * 2, int(src_h * scale) // 2 * 2


def track_x(path: list[dict], t: float) -> float:
    """Face centre (0..1 of source width) at time t, eased between keyframes."""
    if not path:
        return 0.5
    if t <= path[0]["t"]:
        return path[0]["x"]
    for a, b in zip(path, path[1:]):
        if a["t"] <= t < b["t"]:
            k = (t - a["t"]) / (b["t"] - a["t"])
            k = k * k * (3 - 2 * k)
            return a["x"] + (b["x"] - a["x"]) * k
    return path[-1]["x"]
