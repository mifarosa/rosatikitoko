"""Language-aware text helpers: casing and profanity masking."""

from __future__ import annotations

import re

_DOTTED = {"tr", "az"}


def upper(text: str, lang: str = "tr") -> str:
    """Uppercase with Turkish dotted and dotless i handled correctly."""
    if lang in _DOTTED:
        text = text.replace("i", "İ").replace("ı", "I")
    return text.upper()


def lower(text: str, lang: str = "tr") -> str:
    if lang in _DOTTED:
        text = text.replace("İ", "i").replace("I", "ı")
    return text.lower()


# Stems are written so that everyday words sharing the same letters do not match:
# "götür-" (to carry), "sikke" (coin), "siklet" (weight class), "amin" (amen) and "ama" (but) stay untouched.
_PROFANE = re.compile(
    r"""^(?:
        a(?:mk|q|mq) | am[ıi]nako\w* | amına\w* | amını\w* | amcı[kğ]\w*
      | sik(?!ke|let|lon|lam)\w* | sıktır\w*
      | orospu\w* | orosbu\w* | oç(?:lar\w*|u\w*)?
      | piç(?!et)\w* | yarra[kğ]\w* | yara[k](?:lar\w*)?
      | göt(?!ür)\w* | ibne\w* | kahpe\w* | kaltak\w* | gavat\w* | pezeven[kg]\w* | puşt\w*
      | taşa[kğ]\w* | daşşa[kğ]\w*
      | (?:mother)?fuck\w* | (?:bull)?shit\w* | bitch\w* | asshole\w* | cunt\w* | nigg\w+
    )$""",
    re.VERBOSE,
)
_CORE = re.compile(r"^(\W*)(.*?)(\W*)$", re.DOTALL)


def is_profane(word: str, lang: str = "tr") -> bool:
    core = _CORE.match(word).group(2)
    return any(_PROFANE.match(form) for form in {lower(core, lang), core.lower()})


def mask(word: str) -> str:
    """Keep the first letter and punctuation, star out the rest."""
    head, core, tail = _CORE.match(word).groups()
    return head + core[:1] + "*" * min(max(len(core) - 1, 2), 5) + tail


def flagged(word: dict, lang: str) -> bool:
    """Whether a word gets censored. The user's own choice wins over the word list."""
    return bool(word.get("bleep", is_profane(word["w"], lang)))
