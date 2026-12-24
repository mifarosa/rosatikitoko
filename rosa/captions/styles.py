"""Caption presets and the default edit every new clip starts from."""

from __future__ import annotations

import copy

# mode: highlight = active word changes colour, box = active word sits on a plate, word = one word at a time,
#       reveal = words appear as they are spoken, line = whole line without word effects.
PRESETS: dict[str, dict] = {
    "vurgu": {
        "label": "Vurgu", "mode": "highlight", "font": "Montserrat Black", "size": 78, "upper": True,
        "color": "#FFFFFF", "active": "#FFD400", "outline": "#000000", "outline_w": 9, "shadow": 3,
        "plate": "", "max_words": 4, "pop": True,
    },
    "etiket": {
        "label": "Etiket", "mode": "box", "font": "Poppins ExtraBold", "size": 74, "upper": False,
        "color": "#FFFFFF", "active": "#FFFFFF", "outline": "#000000", "outline_w": 6, "shadow": 0,
        "plate": "#D6225B", "max_words": 4, "pop": False,
    },
    "tekkelime": {
        "label": "Tek kelime", "mode": "word", "font": "Anton", "size": 130, "upper": True,
        "color": "#FFFFFF", "active": "#FFFFFF", "outline": "#000000", "outline_w": 10, "shadow": 4,
        "plate": "", "max_words": 1, "pop": True,
    },
    "akis": {
        "label": "Akış", "mode": "reveal", "font": "Rubik Black", "size": 76, "upper": False,
        "color": "#FFFFFF", "active": "#7CF5C4", "outline": "#000000", "outline_w": 8, "shadow": 2,
        "plate": "", "max_words": 5, "pop": False,
    },
    "cizgiroman": {
        "label": "Çizgi roman", "mode": "highlight", "font": "Bangers", "size": 98, "upper": True,
        "color": "#FFE94A", "active": "#FF5A3C", "outline": "#000000", "outline_w": 10, "shadow": 6,
        "plate": "", "max_words": 3, "pop": True,
    },
    "yayinci": {
        "label": "Yayıncı", "mode": "highlight", "font": "Luckiest Guy", "size": 84, "upper": True,
        "color": "#FFFFFF", "active": "#53FC18", "outline": "#000000", "outline_w": 10, "shadow": 4,
        "plate": "", "max_words": 3, "pop": True,
    },
    "sohbet": {
        "label": "Sohbet", "mode": "line", "font": "Poppins ExtraBold", "size": 56, "upper": False,
        "color": "#FFFFFF", "active": "#FFFFFF", "outline": "#000000", "outline_w": 0, "shadow": 0,
        "plate": "#000000", "max_words": 7, "pop": False,
    },
    "sade": {
        "label": "Sade", "mode": "line", "font": "Barlow Condensed ExtraBold", "size": 80, "upper": False,
        "color": "#FFFFFF", "active": "#FFFFFF", "outline": "#000000", "outline_w": 6, "shadow": 0,
        "plate": "", "max_words": 6, "pop": False,
    },
}

DEFAULT_EDIT: dict = {
    "in": 0.0,
    "out": 0.0,
    "cuts": [],
    "speed": 1.0,
    "layout": {
        "mode": "fill",
        "fill": {"x": 0.5, "y": 0.5, "zoom": 1.0},
        "fit": {"zoom": 1.0, "bg": "blur"},
        "split": {
            "ratio": 0.36,
            "cam_first": True,
            "cam": {"x": 0.02, "y": 0.62, "w": 0.3},
            "game": {"x": 0.5, "y": 0.5, "zoom": 1.0},
        },
    },
    "captions": {"on": True, "preset": "vurgu", "y": 0.68, "max_lines": 2, **PRESETS["vurgu"]},
    "title": {"on": False, "text": "", "y": 0.17, "size": 58, "color": "#000000", "plate": "#FFFFFF", "seconds": 0},
    "handle": {"on": False, "text": "", "y": 0.885},
    "audio": {"normalize": True, "gain": 0.0, "censor": "off"},
}
DEFAULT_EDIT["captions"].pop("label")


def default_edit() -> dict:
    return copy.deepcopy(DEFAULT_EDIT)
