"""Maps source time to output time after trimming, cutting and speed changes."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Timeline:
    """Kept frame ranges [first, last) of a constant-frame-rate clip, played at `speed`."""

    ranges: tuple[tuple[int, int], ...]
    fps: float
    speed: float = 1.0

    @classmethod
    def build(cls, start: float, end: float, cuts: list[list[float]], fps: float, speed: float = 1.0) -> Timeline:
        """Snap everything to whole frames so video and audio lengths match exactly."""
        first, last = round(start * fps), round(end * fps)
        if last <= first:
            raise ValueError("Kesit boş: bitiş başlangıçtan sonra olmalı.")
        kept: list[tuple[int, int]] = []
        cursor = first
        for a, b in sorted((round(c[0] * fps), round(c[1] * fps)) for c in cuts):
            a, b = max(a, first), min(b, last)
            if b <= a or b <= cursor:
                continue
            if a > cursor:
                kept.append((cursor, a))
            cursor = b
        if cursor < last:
            kept.append((cursor, last))
        if not kept:
            raise ValueError("Bütün kesit silinmiş. En az bir parça bırak.")
        return cls(tuple(kept), float(fps), speed)

    @property
    def frames(self) -> int:
        return sum(b - a for a, b in self.ranges)

    @property
    def duration(self) -> float:
        return self.frames / self.fps / self.speed

    @property
    def seconds(self) -> list[tuple[float, float]]:
        return [(a / self.fps, b / self.fps) for a, b in self.ranges]

    def to_output(self, t: float) -> float:
        """Output time for source time `t`. Times inside a cut collapse to the joint."""
        done = 0.0
        for a, b in self.seconds:
            if t <= a:
                break
            done += min(t, b) - a
            if t <= b:
                break
        return done / self.speed

    def to_source(self, t: float, *, closing: bool = False) -> float:
        """Source time for output time `t`. At a joint, `closing` picks the side before the cut."""
        left = t * self.speed
        pieces = self.seconds
        for i, (a, b) in enumerate(pieces):
            size = b - a
            last = i == len(pieces) - 1
            if left < size - 1e-9 or last or (closing and left <= size + 1e-9):
                return a + min(max(left, 0.0), size)
            left -= size
        return pieces[-1][1]

    def visible(self, start: float, end: float) -> tuple[float, float] | None:
        """Output interval of a source interval, or None when most of it was cut away."""
        shown = sum(max(0.0, min(end, b) - max(start, a)) for a, b in self.seconds)
        if shown <= 0 or shown < 0.35 * (end - start):
            return None
        return self.to_output(start), self.to_output(end)
