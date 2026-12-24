"""Finds promising moments without any online service."""

from __future__ import annotations

import numpy as np


def _smooth(x: np.ndarray, n: int) -> np.ndarray:
    if n < 2 or len(x) < n:
        return x
    return np.convolve(np.pad(x, (n // 2, n - 1 - n // 2), mode="edge"), np.ones(n) / n, mode="valid")


def _snap(start: float, end: float, words: list[dict], reach: float = 4.0) -> tuple[float, float]:
    """Move edges to pauses in speech so clips do not begin or end mid-sentence."""
    if not words:
        return start, end
    starts = [w["s"] for i, w in enumerate(words) if i == 0 or w["s"] - words[i - 1]["e"] > 0.45]
    ends = [w["e"] for i, w in enumerate(words) if i + 1 == len(words) or words[i + 1]["s"] - w["e"] > 0.45]
    s = min(starts, key=lambda t: abs(t - start), default=start)
    e = min(ends, key=lambda t: abs(t - end), default=end)
    start = max(0.0, s - 0.25) if abs(s - start) <= reach else start
    end = e + 0.35 if abs(e - end) <= reach else end
    return start, end


def _pick(score: np.ndarray, step: float, duration: float, length: float, count: int, reason: str,
          words: list[dict]) -> list[dict]:
    score = score.copy()
    window = max(1, round(length / step))
    out: list[dict] = []
    floor = float(np.median(score))
    spread = float(score.std()) or 1.0
    while len(out) < count and len(score):
        i = int(score.argmax())
        if score[i] < floor + 0.6 * spread:
            break
        # The build-up matters more than the aftermath, so the peak sits at two thirds.
        start = max(0.0, i * step - length * 0.65)
        end = min(duration, start + length)
        start, end = _snap(max(0.0, end - length), end, words)
        out.append({"s": round(start, 2), "e": round(min(end, duration), 2), "title": "", "why": reason,
                    "score": round(float((score[i] - floor) / spread), 2)})
        score[max(0, i - window): i + window] = floor - 10 * spread
    return out


def from_heatmap(heat: list[float], duration: float, words: list[dict], length: float = 35, count: int = 6) -> list[dict]:
    """YouTube's own "most replayed" curve is the strongest signal available."""
    if len(heat) < 10 or not duration:
        return []
    curve = np.asarray(heat, dtype=float)
    step = duration / len(curve)
    # The opening is always the most replayed part; it says nothing about the content.
    curve[: max(1, round(len(curve) * 0.03))] = np.median(curve)
    return _pick(curve, step, duration, length, count, "En çok tekrar izlenen yer", words)


def from_audio(levels: np.ndarray, per_second: int, duration: float, words: list[dict], length: float = 35,
               count: int = 8) -> list[dict]:
    """Sudden excitement: loud compared with the surrounding minutes, not just loud."""
    if len(levels) < per_second * 20:
        return []
    db = 20 * np.log10(np.maximum(levels, 1e-4))
    seconds = db[: len(db) // per_second * per_second].reshape(-1, per_second)
    loud = _smooth(np.percentile(seconds, 80, axis=1), 3)
    background = _smooth(loud, min(181, len(loud) // 2 * 2 - 1))
    return _pick(loud - background, 1.0, duration, length, count, "Ses burada yükseliyor", words)


def silences(levels: np.ndarray, per_second: int, words: list[dict], start: float, end: float,
             shortest: float = 0.6) -> list[list[float]]:
    """Quiet gaps between words that can be cut without touching speech."""
    if not len(levels):
        return []
    speech = [w for w in words if not w.get("hide") and w["e"] > start and w["s"] < end]
    if speech:
        edges = [start, *(t for w in speech for t in (w["s"], w["e"])), end]
        gaps = [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2)]
    else:
        gaps = [(start, end)]
    reference = float(np.percentile(levels, 90)) or 1.0
    quiet = levels < reference * 0.18
    cuts: list[list[float]] = []
    for a, b in gaps:
        i, j = int(np.ceil((a + 0.12) * per_second)), int((b - 0.12) * per_second)
        run = None
        for k in range(i, min(j, len(quiet)) + 1):
            on = k < min(j, len(quiet)) and quiet[k]
            if on and run is None:
                run = k
            elif not on and run is not None:
                if (k - run) / per_second >= shortest - 0.24:
                    cuts.append([round(run / per_second, 3), round(k / per_second, 3)])
                run = None
    return cuts
