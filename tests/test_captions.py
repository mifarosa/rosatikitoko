import copy
import re

import pytest

from rosa.captions import text
from rosa.captions.ass import build_script
from rosa.captions.fonts import FONTS, metrics
from rosa.captions.styles import PRESETS, default_edit
from rosa.timeline import Timeline


def words(*items):
    return [{"id": i, "s": s, "e": e, "w": w} for i, (w, s, e) in enumerate(items)]


def test_turkish_casing():
    assert text.upper("ışık içinde şiir", "tr") == "IŞIK İÇİNDE ŞİİR"
    assert text.upper("in this", "en") == "IN THIS"
    assert text.lower("IŞIK İÇİNDE", "tr") == "ışık içinde"


@pytest.mark.parametrize("word", "ama aman amin amca amaç götürdüm götür siklet sikke sıkça sıkma sıkıntı boks ocak piyano taşa".split())
def test_everyday_words_are_not_censored(word):
    assert not text.is_profane(word)


@pytest.mark.parametrize("word", ["amk", "Siktir!", "SİKTİR", "piç,", "götünü", "orospu"])
def test_profanity_is_masked(word):
    assert text.is_profane(word)
    assert text.mask("siktir!") == "s*****!"


def test_every_font_covers_turkish():
    for family in FONTS:
        assert metrics(family).printable("ğĞşŞıİöÖüÜçÇ") == "ğĞşŞıİöÖüÜçÇ", family


@pytest.mark.parametrize("preset", PRESETS)
def test_presets_produce_events(preset):
    edit = default_edit()
    edit["captions"].update({k: v for k, v in PRESETS[preset].items() if k != "label"})
    script, groups = build_script(edit, words(("merhaba", 0.2, 0.6), ("dünya", 0.6, 1.1)), "tr",
                                  Timeline.build(0, 3, [], 30), preview=False)
    assert script.count("Dialogue:") >= 2 and groups


def test_markup_in_speech_cannot_reach_ass():
    edit = default_edit()
    edit["title"].update(on=True, text="{\\pos(0,0)}x\\Ny")
    script, _ = build_script(edit, words(("{\\fs900}hey", 0, 1)), "tr", Timeline.build(0, 2, [], 30), preview=False)
    body = script.split("[Events]")[1]
    assert "\\fs900" not in body and "\\pos(0,0)" not in body and "\\Ny" not in body


def test_long_word_is_shrunk_to_fit():
    edit = default_edit()
    script, _ = build_script(edit, words(("muvaffakiyetsizleştiricileştiriveremeyebileceklerimizdenmişsinizcesine", 0, 1)), "tr",
                             Timeline.build(0, 2, [], 30), preview=False)
    assert "\\fscx" in script and "fscx100" not in script.split("[Events]")[1]


@pytest.mark.parametrize("change", [*({"preset": p} for p in PRESETS), {"preset": "vurgu", "outline_w": 20}, {"preset": "akis", "pop": True}],
                         ids=lambda c: "-".join(map(str, c.values())))
def test_no_word_touches_the_next_one(change):
    edit = default_edit()
    style = edit["captions"]
    style.update({k: v for k, v in PRESETS[change["preset"]].items() if k != "label"}, size=60)
    style.update(change)
    script, _ = build_script(edit, words(("o", 0, 0.4), ("güzelmişti", 0.4, 1), ("mi", 1, 1.4)), "tr",
                             Timeline.build(0, 3, [], 30), preview=False)
    if style["mode"] == "word":
        return
    font, spans = metrics(style["font"]), []
    for word in ("o", "güzelmişti", "mi"):
        # The last line that shows a word enlarged is the one where it takes the most room.
        word = text.upper(word, "tr") if style["upper"] else word
        lines = [line for line in script.splitlines() if line.endswith("}" + word)]
        middle = {re.search(r"\\pos\(([\d.]+)", line)[1] for line in lines}
        scales = [float((re.findall(r"\\fscx([\d.]+)", line) or [100])[-1]) / 100 for line in lines]
        assert len(middle) == 1
        rest, grown = (font.width(word, style["size"]) * k / 2 + style["outline_w"] for k in (1, max(scales)))
        spans.append((float(middle.pop()), rest, grown))
    for (left, *_, wide), (right, rest, _) in zip(spans, spans[1:]):
        assert left + wide < right - rest
    for (left, rest, _), (right, *_, wide) in zip(spans, spans[1:]):
        assert left + rest < right - wide
    for x in re.findall(r"Dialogue: 1,.*?\\pos\(([\d.]+)", script)[1:]:  # Plates behind the second and third word
        assert any(left + rest < float(x) < right for (left, rest, _), (right, *_) in zip(spans, spans[1:]))


def test_cut_words_vanish_and_the_rest_moves_forward():
    edit = default_edit()
    spoken = words(("bir", 0, 1), ("iki", 2, 3), ("üç", 4, 5))
    timeline = Timeline.build(0, 6, [[1.5, 3.5]], 30)
    final, _ = build_script(edit, spoken, "tr", timeline, preview=False)
    preview, groups = build_script(edit, spoken, "tr", timeline, preview=True)
    assert "İKİ" not in final and "İKİ" not in preview
    assert "0:00:02.00" in final  # "üç" starts at 4 s in the source, 2 s in the video.
    assert "0:00:04.00" in preview
    assert [i for g in groups for i in g["ids"]] == [0, 2]


def test_edits_are_not_modified():
    edit = default_edit()
    before = copy.deepcopy(edit)
    build_script(edit, words(("a", 0, 1)), "tr", Timeline.build(0, 2, [], 30), preview=False)
    assert edit == before


def spoken(text, gap=0.02):
    out, t = [], 0.0
    for word in text.split():
        out.append((word, round(t, 2), round(t + 0.3, 2)))
        t += 0.3 + gap
    return words(*out)


@pytest.mark.parametrize("text,wanted", [
    ("yani gerçekten inanılmaz, üç kişiyi aynı anda indirdik.", ["yani gerçekten inanılmaz,", "üç kişiyi", "aynı anda indirdik."]),
    ("bir daha izleyelim mi bence izleyelim artık.", ["bir daha izleyelim mi", "bence izleyelim artık."]),
    ("bunu hiç beklemiyordum açıkçası arkadaşlar.", ["bunu hiç beklemiyordum", "açıkçası arkadaşlar."]),
])
def test_captions_break_where_people_would_pause(text, wanted):
    edit = default_edit()
    edit["captions"]["upper"] = False
    source = spoken(text)
    _, groups = build_script(edit, source, "tr", Timeline.build(0, 20, [], 30), preview=False)
    assert [" ".join(source[i]["w"] for i in g["ids"]) for g in groups] == wanted


def test_manual_break_and_word_limit_are_respected():
    edit = default_edit()
    source = spoken("bir iki üç dört beş altı yedi sekiz dokuz on")
    source[2]["br"] = True
    _, groups = build_script(edit, source, "tr", Timeline.build(0, 20, [], 30), preview=False)
    assert any(g["ids"][0] == 2 for g in groups)
    assert max(len(g["ids"]) for g in groups) <= edit["captions"]["max_words"]
    assert [i for g in groups for i in g["ids"]] == list(range(10))


def test_text_stays_grouped_when_captions_are_off():
    edit = default_edit()
    edit["captions"]["on"] = False
    script, groups = build_script(edit, spoken("bir iki üç."), "tr", Timeline.build(0, 5, [], 30), preview=True)
    assert "Dialogue:" not in script and [g["ids"] for g in groups] == [[0, 1, 2]]


@pytest.mark.parametrize("start,shown", [(0.4, True), (0.6, False)])
def test_a_word_is_shown_when_its_middle_is_in_the_clip(start, shown):
    script, _ = build_script(default_edit(), words(("yarım", 0, 1), ("tam", 1.1, 2)), "tr",
                             Timeline.build(start, 3, [], 30), preview=False)
    assert ("YARIM" in script) is shown and "TAM" in script


def test_first_frame_shows_the_word_on_its_plate():
    edit = default_edit()
    edit["captions"].update({k: v for k, v in PRESETS["etiket"].items() if k != "label"})
    script, _ = build_script(edit, spoken("merhaba dünya."), "tr", Timeline.build(0, 5, [], 30), preview=False)
    assert "\\fad" not in script
