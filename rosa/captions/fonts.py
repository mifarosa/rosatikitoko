"""Bundled caption fonts and exact text measurement."""

from __future__ import annotations

import functools
import struct
from dataclasses import dataclass

import uharfbuzz as hb

from ..config import FONTS_DIR

# Family name as stored inside the font file -> file name.
FONTS = {
    "Montserrat Black": "Montserrat_900Black.ttf",
    "Poppins ExtraBold": "Poppins_800ExtraBold.ttf",
    "Rubik Black": "Rubik_900Black.ttf",
    "Barlow Condensed ExtraBold": "BarlowCondensed_800ExtraBold.ttf",
    "Anton": "Anton_400Regular.ttf",
    "Bebas Neue": "BebasNeue_400Regular.ttf",
    "Bangers": "Bangers_400Regular.ttf",
    "Luckiest Guy": "LuckiestGuy_400Regular.ttf",
}
DEFAULT_FONT = "Montserrat Black"


@dataclass(frozen=True)
class FontMetrics:
    upem: int
    ascent: int
    descent: int
    cap_height: int
    font: hb.Font
    chars: frozenset[int]

    def ass_size(self, em_px: float) -> float:
        """libass sizes fonts by ascent + descent, while designers think in em pixels."""
        return em_px * (self.ascent + self.descent) / self.upem

    def width(self, text: str, em_px: float) -> float:
        return _advance(self.font, text) * em_px / self.upem

    def cap_px(self, em_px: float) -> float:
        return self.cap_height * em_px / self.upem

    def middle_shift(self, em_px: float) -> float:
        """Offset that moves a middle-aligned ASS line so its capitals are optically centred."""
        return (self.cap_height - (self.ascent - self.descent)) / 2 * em_px / self.upem

    def printable(self, text: str) -> str:
        """Drop characters the font cannot draw, such as emoji."""
        return "".join(c for c in text if c.isspace() or ord(c) in self.chars)


@functools.lru_cache(maxsize=8192)
def _advance(font: hb.Font, text: str) -> int:
    buf = hb.Buffer()
    buf.add_str(text)
    buf.guess_segment_properties()
    hb.shape(font, buf)
    return sum(pos.x_advance for pos in buf.glyph_positions)


@functools.lru_cache(maxsize=None)
def metrics(family: str) -> FontMetrics:
    file = FONTS.get(family) or FONTS[DEFAULT_FONT]
    face = hb.Face(hb.Blob.from_file_path(str(FONTS_DIR / file)))
    os2 = bytes(face.reference_table("OS/2").data)
    ascent, descent = struct.unpack_from(">HH", os2, 74)
    version = struct.unpack_from(">H", os2, 0)[0]
    cap = struct.unpack_from(">h", os2, 88)[0] if version >= 2 else 0
    return FontMetrics(face.upem, ascent, descent, cap or int(face.upem * 0.7), hb.Font(face), frozenset(face.unicodes))
