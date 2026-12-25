"""Groups words into captions and writes the ASS script used by both preview and render.

Every word is positioned on its own from measured widths. That keeps neighbours still while the
active word grows, which a single flowing ASS line cannot do.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ..timeline import Timeline
from . import text as tx
from .fonts import FONTS, DEFAULT_FONT, FontMetrics, metrics

WIDTH, HEIGHT = 1080, 1920
MAX_LINE = 880  # Leaves room for TikTok's buttons on the right.
LINE_GAP = 1.28
PAUSE = 0.7
PLATE_PAD = 0.24  # The plate behind a word sticks out by this share of the letter size.
PEAK, SETTLED = 0.12, 0.06  # How much the active word grows, first for a moment and then for as long as it is spoken.
REACH = 0.07  # How far it may spread to each side once settled, as a share of the letter size.


@dataclass
class Word:
    id: int
    text: str
    start: float
    end: float
    breaks: bool = False
    width: float = 0.0


@dataclass
class Caption:
    words: list[Word]
    start: float = 0.0
    end: float = 0.0
    lines: list[list[Word]] = field(default_factory=list)
    scale: float = 1.0


def _colour(value: str, alpha: int = 0) -> str:
    r, g, b = value[1:3], value[3:5], value[5:7]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _tag_colour(value: str) -> str:
    return "&H" + _colour(value)[4:] + "&"


def _time(t: float) -> str:
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _safe(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def _plate(w: float, h: float, radius: float) -> str:
    """ASS drawing of a rounded rectangle whose top-left corner is the origin."""
    r = min(radius, w / 2, h / 2)
    k = r * 0.4477
    w, h = round(w, 1), round(h, 1)
    return (
        f"m {r:.1f} 0 l {w - r:.1f} 0 b {w - k:.1f} 0 {w} {k:.1f} {w} {r:.1f} "
        f"l {w} {h - r:.1f} b {w} {h - k:.1f} {w - k:.1f} {h} {w - r:.1f} {h} "
        f"l {r:.1f} {h} b {k:.1f} {h} 0 {h - k:.1f} 0 {h - r:.1f} "
        f"l 0 {r:.1f} b 0 {k:.1f} {k:.1f} 0 {r:.1f} 0"
    )


def _wrap(words: list[Word], space: float, limit: float) -> list[list[Word]]:
    lines: list[list[Word]] = [[]]
    used = 0.0
    for word in words:
        extra = word.width + (space if lines[-1] else 0)
        if lines[-1] and used + extra > limit:
            lines.append([])
            used, extra = 0.0, word.width
        lines[-1].append(word)
        used += extra
    if len(lines) == 2:
        # Two balanced lines read better than a long one followed by a leftover word.
        def spread(i: int) -> float:
            a, b = _line_width(words[:i], space), _line_width(words[i:], space)
            return max(a, b) if max(a, b) <= limit else float("inf")

        cut = min(range(1, len(words)), key=spread)
        if spread(cut) < float("inf"):
            lines = [words[:cut], words[cut:]]
    return lines


def _gap(style: dict, font: FontMetrics) -> float:
    """Space between two words, wide enough that outlines, plates and a growing word do not close it."""
    size, outline = style["size"], style["outline_w"]
    gap = max(font.width(" ", size) + size * 0.06, outline * 2 + size * 0.1)
    if style["mode"] == "box":
        gap = max(gap, outline + size * (PLATE_PAD + 0.04))
    return gap + (size * REACH if style["pop"] else 0)


def _grown(by: float, scale: float, word: Word, size: float) -> str:
    """Tags for a word that grew by a share of its size. Long words spread less, so they stay clear of their neighbours."""
    aside = min(by, by / SETTLED * 2 * REACH * size / max(word.width, 1))
    return f"\\fscx{scale * (1 + aside) * 100:.1f}\\fscy{scale * (1 + by) * 100:.1f}"


def _line_width(words: list[Word], space: float) -> float:
    return sum(w.width for w in words) + space * max(0, len(words) - 1)


def prepare_words(raw: list[dict], style: dict, timeline: Timeline, lang: str, censor: bool) -> list[Word]:
    font = metrics(style["font"])
    out: list[Word] = []
    carry = False
    for item in raw:
        carry = carry or bool(item.get("br"))
        if item.get("hide"):
            continue
        shown = timeline.visible(item["s"], max(item["e"], item["s"] + 0.04))
        if shown is None:
            continue
        label = item["w"].strip()
        if censor and tx.flagged(item, lang):
            label = tx.mask(label)
        if style["upper"]:
            label = tx.upper(label, lang)
        label = font.printable(_safe(label)).strip()
        if not label:
            continue
        out.append(Word(item["id"], label, shown[0], shown[1], carry, font.width(label, style["size"])))
        carry = False
    return out


# Small words that belong to the next word (or the previous one). Captions should not split them off.
_LEANS_ON_NEXT = {
    "tr": set("bir bu şu o ve ya ama fakat çünkü eğer çok en daha her hiç ne hangi nasıl kaç tam sadece iki üç dört beş on yüz bin".split()),
    "en": set("a an the to of in on at and or but if is are was were my your his her our their i you we they it this that so very".split()),
}
_LEANS_ON_PREVIOUS = {"tr": set("mi mı mu mü misin mısın musun müsün miyiz mıyız de da ki ile ise için gibi kadar bile diye değil".split())}


def _split_phrase(words: list[Word], limit: int, max_lines: int, space: float, lang: str) -> list[list[Word]]:
    """Divide one phrase into captions at the most natural places, keeping their lengths even."""
    plain = [tx.lower(w.text, lang).strip(" .,;:!?…\"'“”()") for w in words]
    forward, back = _LEANS_ON_NEXT.get(lang, set()), _LEANS_ON_PREVIOUS.get(lang, set())
    best: list[tuple[float, int]] = [(0.0, 0)]
    for end in range(1, len(words) + 1):
        options = []
        for begin in range(end - 1, max(-1, end - 1 - limit), -1):
            piece = words[begin:end]
            if len(piece) > 1 and len(_wrap(piece, space, MAX_LINE)) > max_lines:
                break
            cost = 0.12 + 0.6 * ((limit - len(piece)) / limit) ** 2
            cost += 0.35 * (len(piece) == 1 and limit > 2)
            for a, b in zip(piece, piece[1:]):
                cost += 0.5 * (a.text[-1] in ",;:") + 0.3 * (b.start - a.end > 0.35)
            if end < len(words):
                cost += 0.35 * (plain[end - 1] in forward) + 0.45 * (plain[end] in back)
            options.append((best[begin][0] + cost, begin))
        best.append(min(options))
    pieces, end = [], len(words)
    while end:
        begin = best[end][1]
        pieces.append(words[begin:end])
        end = begin
    return pieces[::-1]


def group_words(words: list[Word], style: dict, total: float, lang: str) -> list[Caption]:
    space = _gap(style, metrics(style["font"]))
    limit = 1 if style["mode"] == "word" else max(1, int(style["max_words"]))
    max_lines = max(1, int(style.get("max_lines", 2)))
    phrases: list[list[Word]] = []
    for word in words:
        last = phrases[-1][-1] if phrases else None
        if last is None or word.breaks or word.start - last.end >= PAUSE or last.text[-1] in ".?!…":
            phrases.append([word])
        else:
            phrases[-1].append(word)
    groups = [Caption(piece) for phrase in phrases for piece in _split_phrase(phrase, limit, max_lines, space, lang)]
    for i, cap in enumerate(groups):
        following = groups[i + 1].words[0].start if i + 1 < len(groups) else total
        cap.start = cap.words[0].start
        end = max(cap.words[-1].end, cap.start + 0.25)
        # Hold through short pauses so captions do not flicker.
        cap.end = following if following - end < 0.35 else end + 0.15
        cap.end = max(min(cap.end, following, total), cap.start + 0.05)
        cap.lines = _wrap(cap.words, space, MAX_LINE)
        widest = max(_line_width(line, space) for line in cap.lines)
        cap.scale = min(1.0, MAX_LINE / widest) if widest else 1.0
    return groups


class _Script:
    """Collects ASS events, converting output time to source time when previewing."""

    def __init__(self, to_clock: Callable[[float, bool], float]):
        self.styles: list[str] = []
        self.events: list[str] = []
        self._clock = to_clock

    def style(self, name: str, font: str, size: float, colour: str, outline: str, outline_w: float, shadow: float,
              align: int = 5) -> None:
        self.styles.append(
            f"Style: {name},{font},{size:.2f},{_colour(colour)},{_colour(colour)},{_colour(outline)},"
            f"{_colour('#000000', 110)},0,0,0,0,100,100,0,0,1,{outline_w:.1f},{shadow:.1f},{align},0,0,0,1"
        )

    def add(self, layer: int, start: float, end: float, style: str, body: str) -> None:
        a, b = self._clock(start, False), self._clock(end, True)
        if round(b * 100) > round(a * 100):
            self.events.append(f"Dialogue: {layer},{_time(a)},{_time(b)},{style},,0,0,0,,{body}")

    def render(self) -> str:
        return "\n".join([
            "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {WIDTH}", f"PlayResY: {HEIGHT}",
            f"LayoutResX: {WIDTH}", f"LayoutResY: {HEIGHT}", "ScaledBorderAndShadow: yes", "WrapStyle: 2",
            "YCbCr Matrix: None", "", "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding",
            *self.styles, "", "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
            *self.events, "",
        ])


def _emit_caption(script: _Script, cap: Caption, style: dict, font: FontMetrics) -> None:
    size, space = style["size"] * cap.scale, _gap(style, font)
    step = size * LINE_GAP
    shift = font.middle_shift(size)
    mode, base, active = style["mode"], _tag_colour(style["color"]), _tag_colour(style["active"])
    shrink = f"\\fscx{cap.scale * 100:.1f}\\fscy{cap.scale * 100:.1f}" if cap.scale < 1 else ""
    top = style["y"] * HEIGHT - step * (len(cap.lines) - 1) / 2
    pad_x, pad_y = size * PLATE_PAD, size * 0.2
    plate_h = font.cap_px(size) + pad_y * 2 + size * 0.12
    flat = [w for line in cap.lines for w in line]
    for row, line in enumerate(cap.lines):
        width = _line_width(line, space) * cap.scale
        x = (WIDTH - width) / 2
        y = top + row * step
        if mode == "line" and style["plate"]:
            shape = _plate(width + pad_x * 2, plate_h, size * 0.22)
            script.add(0, cap.start, cap.end, "Plate",
                       f"{{\\an7\\pos({x - pad_x:.1f},{y - plate_h / 2:.1f})\\1c{_tag_colour(style['plate'])}"
                       f"\\1a&H48&\\p1}}{shape}")
        for word in line:
            w = word.width * cap.scale
            at = f"\\pos({x + w / 2:.1f},{y + shift:.1f})"
            i = flat.index(word)
            on = cap.start if i == 0 else word.start
            off = flat[i + 1].start if i + 1 < len(flat) else cap.end
            fade = "\\fad(60,0)" if mode == "reveal" else ""
            if mode == "line":
                script.add(2, cap.start, cap.end, "Caption", f"{{{at}{shrink}}}{word.text}")
            elif mode == "word":
                small, big, full = (f"\\fscx{cap.scale * k:.1f}\\fscy{cap.scale * k:.1f}" for k in (80, 112, 100))
                pop = f"{small}\\t(0,90,{big})\\t(90,150,{full})"
                script.add(2, cap.start, cap.end, "Caption", f"{{{at}{pop if style['pop'] else shrink}}}{word.text}")
            else:
                if mode != "reveal":
                    script.add(2, cap.start, on, "Caption", f"{{{at}{shrink}}}{word.text}")
                if mode == "box":
                    shape = _plate(w + pad_x * 2, plate_h, size * 0.22)
                    script.add(1, on, off, "Plate",
                               f"{{\\an7\\pos({x - pad_x:.1f},{y - plate_h / 2:.1f})"
                               f"\\1c{_tag_colour(style['plate'] or style['active'])}\\p1}}{shape}")
                peak, settled = (_grown(by, cap.scale, word, style["size"]) for by in (PEAK, SETTLED))
                pop = f"\\t(0,70,{peak})\\t(70,140,{settled})" if style["pop"] else ""
                script.add(3, on, off, "Caption", f"{{{at}{shrink}{fade}\\1c{active}{pop}}}{word.text}")
                script.add(2, off, cap.end, "Caption", f"{{{at}{shrink}\\1c{base}}}{word.text}")
            x += w + space * cap.scale


def _emit_title(script: _Script, title: dict, total: float, lang: str) -> None:
    font = metrics("Poppins ExtraBold")
    size = title["size"]
    space = font.width(" ", size)
    lines: list[str] = []
    for paragraph in title["text"].splitlines():
        words = [Word(i, w, 0, 0, width=font.width(w, size))
                 for i, w in enumerate(font.printable(_safe(paragraph)).split())]
        if words:
            lines += [" ".join(w.text for w in line) for line in _wrap(words, space, MAX_LINE - 40)]
    if not lines:
        return
    end = min(total, title["seconds"]) if title["seconds"] else total
    step = size * 1.42
    top = title["y"] * HEIGHT - step * (len(lines) - 1) / 2
    for row, line in enumerate(lines):
        y = top + row * step
        width = font.width(line, size)
        if title["plate"]:
            w, h = width + size * 0.8, size * 1.46
            script.add(4, 0, end, "Plate",
                       f"{{\\an7\\pos({(WIDTH - w) / 2:.1f},{y - h / 2:.1f})\\1c{_tag_colour(title['plate'])}\\p1}}"
                       f"{_plate(w, h, size * 0.3)}")
        script.add(5, 0, end, "Title", f"{{\\pos({WIDTH / 2:.1f},{y + font.middle_shift(size):.1f})}}{line}")


def build_script(edit: dict, words: list[dict], lang: str, timeline: Timeline, *, preview: bool) -> tuple[str, list[dict]]:
    """Return the ASS text and the caption groups (in source time) for the editor list."""
    style = {**edit["captions"]}
    if style["font"] not in FONTS:
        style["font"] = DEFAULT_FONT
    total = timeline.duration
    if preview:
        def clock(t: float, closing: bool) -> float:
            return timeline.to_source(t, closing=closing)
    else:
        def clock(t: float, closing: bool) -> float:
            return t
    script = _Script(clock)
    font = metrics(style["font"])
    script.style("Caption", style["font"], font.ass_size(style["size"]), style["color"], style["outline"],
                 style["outline_w"], style["shadow"])
    script.style("Plate", "Montserrat Black", 20, "#000000", "#000000", 0, 0, 7)
    # The editor lists the text in these groups, so they are made even when captions are switched off.
    groups = group_words(prepare_words(words, style, timeline, lang, edit["audio"]["censor"] != "off"), style, total, lang)
    if style["on"]:
        for cap in groups:
            _emit_caption(script, cap, style, font)
    title, handle = edit["title"], edit["handle"]
    poppins = metrics("Poppins ExtraBold")
    script.style("Title", "Poppins ExtraBold", poppins.ass_size(title["size"]), title["color"], "#000000",
                 0 if title["plate"] else 6, 0)
    if title["on"]:
        _emit_title(script, title, total, lang)
    if handle["on"] and handle["text"].strip():
        script.style("Handle", "Poppins ExtraBold", poppins.ass_size(34), "#FFFFFF", "#000000", 2, 0)
        label = poppins.printable(_safe(handle["text"].strip()))
        script.add(5, 0, total, "Handle", f"{{\\pos({WIDTH / 2:.0f},{handle['y'] * HEIGHT:.0f})\\alpha&H40&}}{label}")
    listing = [
        {"s": round(timeline.to_source(c.start), 3), "e": round(timeline.to_source(c.end, closing=True), 3),
         "ids": [w.id for w in c.words]}
        for c in groups
    ]
    return script.render(), listing
