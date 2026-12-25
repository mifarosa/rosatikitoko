import json

import numpy as np
import pytest

from rosa.ai.highlights import from_audio, from_heatmap, silences
from rosa.ai.transcribe import clean_words
from rosa.media.framing import HEIGHT, WIDTH, Rect, cam_rect, cover, fit_size, split_cells, track_x
from rosa.media.section import StreamInput
from rosa.sources import ytdlp
from rosa.sources.stream import Converter, Relay
from rosa.timeline import Timeline


def test_timeline_merges_overlapping_cuts():
    t = Timeline.build(1, 11, [[3, 4], [3.5, 5], [10.5, 20]], 30)
    assert t.seconds == [(1, 3), (5, 10.5)] and t.duration == 7.5
    assert t.to_output(6) == 3 and t.to_source(3) == 6
    assert t.to_source(2) == 5 and t.to_source(2, closing=True) == 3


def test_timeline_speed_and_empty_selection():
    assert Timeline.build(0, 10, [], 30, 2.0).duration == 5
    with pytest.raises(ValueError):
        Timeline.build(0, 5, [[0, 5]], 30)


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920), (1280, 720), (720, 720), (640, 360), (854, 480)])
@pytest.mark.parametrize("x,zoom", [(0, 1), (1, 1), (0.5, 2.5)])
def test_crops_stay_inside_the_source(size, x, zoom):
    for cell_h in (HEIGHT, *split_cells(0.36)):
        w, h, left, top = cover(*size, WIDTH, cell_h, x, x, zoom).even(*size)
        assert left >= 0 and top >= 0 and left + w <= size[0] and top + h <= size[1]
        assert w % 2 == h % 2 == 0
        assert abs(w / h - WIDTH / cell_h) < 0.04
    w, h, left, top = cam_rect(*size, {"x": 0.95, "y": 0.95, "w": 0.4}, 690).even(*size)
    assert left + w <= size[0] and top + h <= size[1]


def test_fit_never_exceeds_cover():
    assert fit_size(1920, 1080, 1) == (1080, 606)
    assert fit_size(1920, 1080, 4) == (3412, 1920)


def test_camera_eases_between_keyframes():
    path = [{"t": 0, "x": 0.2}, {"t": 1, "x": 0.2}, {"t": 2, "x": 0.8}]
    assert track_x(path, 0.5) == 0.2 and track_x(path, 9) == 0.8 and track_x(path, 1.5) == pytest.approx(0.5)


def test_moments_from_signals():
    levels = np.abs(np.random.default_rng(1).normal(0.02, 0.004, 20 * 1800))
    levels[20 * 900: 20 * 906] = 0.4
    best = from_audio(levels, 20, 1800, [])[0]
    assert best["s"] < 900 < best["e"]
    heat = [0.3] * 100
    heat[0], heat[60] = 1.0, 0.95
    assert from_heatmap(heat, 3600, [])[0]["s"] == pytest.approx(2137, abs=5)


def test_silences_never_touch_words():
    levels = np.full(1000, 0.5)
    levels[300:420] = 0.01
    cuts = silences(levels, 100, [{"s": 0.2, "e": 2.9}, {"s": 4.3, "e": 9.0}], 0, 10)
    assert len(cuts) == 1 and cuts[0][0] >= 3.0 and cuts[0][1] <= 4.2


def test_whisper_output_is_cleaned():
    rows = [(" Altyazı M.K.", [(" Altyazı", 0, 1), (" M.K.", 1, 2)]),
            (" Selam, nasılsın", [(" Selam", 2, 2.4), (",", 2.4, 2.5), (" nasıl", 2.5, 2.9), ("sın", 2.9, 3.1)])]
    assert [w["w"] for w in clean_words(rows)] == ["Selam,", "nasılsın"]


YOUTUBE = [
    {"url": "https://a/18", "protocol": "https", "ext": "mp4", "height": 360, "vcodec": "avc1", "acodec": "mp4a", "tbr": 500},
    {"url": "https://a/137", "protocol": "https", "ext": "mp4", "height": 1080, "vcodec": "avc1", "acodec": "none", "tbr": 4000, "fps": 30},
    {"url": "https://a/248", "protocol": "https", "ext": "webm", "height": 1080, "vcodec": "vp9", "acodec": "none", "tbr": 2500, "fps": 30},
    {"url": "https://a/313", "protocol": "https", "ext": "webm", "height": 2160, "vcodec": "vp9", "acodec": "none", "tbr": 15000},
    {"url": "https://a/140", "protocol": "https", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 129, "language_preference": 10},
    {"url": "https://a/140-en", "protocol": "https", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 200, "language_preference": -1},
    {"url": "https://a/sb", "protocol": "mhtml", "ext": "mhtml", "height": 90},
]
KICK = [{"url": f"https://k/{h}.m3u8", "protocol": "m3u8_native", "ext": "mp4", "height": h, "tbr": h * 5, "fps": f}
        for h, f in ((160, 30), (360, 30), (480, 30), (720, 60), (1080, 60))]


def test_youtube_uses_sharp_picture_and_original_sound():
    picked = ytdlp.best_inputs({"formats": YOUTUBE}, 1080)
    assert [i.url for i in picked] == ["https://a/137", "https://a/140"]
    assert ytdlp.best_inputs({"formats": YOUTUBE}, 2160)[0].url == "https://a/313"
    assert ytdlp.preview_source({"formats": YOUTUBE}).kind == "file"
    without_plain = ytdlp.preview_source({"formats": YOUTUBE[1:]})
    assert without_plain.kind == "convert" and len(without_plain.inputs) == 2


def test_kick_plays_a_light_variant_and_cuts_the_best_one():
    assert ytdlp.best_inputs({"formats": KICK}, 1080)[0].url == "https://k/1080.m3u8"
    preview = ytdlp.preview_source({"formats": KICK})
    assert preview.kind == "hls" and preview.inputs[0].url == "https://k/480.m3u8"


def test_captions_from_youtube():
    raw = json.dumps({"events": [{"tStartMs": 1000, "dDurationMs": 2000, "segs": [{"utf8": "merhaba"}, {"utf8": " dünya", "tOffsetMs": 600}]}]})
    assert [(w["w"], w["s"]) for w in ytdlp.parse_json3(raw)] == [("merhaba", 1.0), ("dünya", 1.6)]
    song = json.dumps({"events": [{"tStartMs": 0, "dDurationMs": 900, "segs": [{"utf8": "[Müzik]"}]},
                                  {"tStartMs": 1000, "dDurationMs": 900, "segs": [{"utf8": "♪ hadi [alkış] gel ♪"}]}]})
    assert [w["w"] for w in ytdlp.parse_json3(song)] == ["hadi", "gel"]


def test_captions_are_taken_in_the_spoken_language():
    def track(url):
        return [{"ext": "vtt", "url": "x"}, {"ext": "json3", "url": url}]

    info = {"language": "en-US", "subtitles": {"de": track("elle-de"), "en-GB": track("elle-en")},
            "automatic_captions": {"tr": track("ceviri-tr"), "en": track("oto-en"), "en-orig": track("asil-en")}}
    assert ytdlp.spoken_language(info) == "en" and ytdlp.spoken_language({"language": None}) == ""
    assert ytdlp.caption_track(info, "auto")["url"] == "elle-en"
    assert ytdlp.caption_track({**info, "subtitles": None}, "en")["url"] == "asil-en"
    assert ytdlp.caption_track(info, "de")["url"] == "elle-de"
    assert ytdlp.caption_track(info, "fr") is None


def test_playlists_only_expose_known_addresses():
    relay = Relay()
    text = relay.rewrite("p", '#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:4,\nseg/1.ts?x=1\n', "https://cdn/x/m.m3u8")
    assert "https://" not in text
    token = text.splitlines()[-1].split(".")[0]
    assert relay.lookup("p", token) == "https://cdn/x/seg/1.ts?x=1"
    assert relay.lookup("baska", token) is None and relay.lookup("p", "uydurma") is None


def test_converted_playlist_covers_everything():
    text = Converter.playlist(9.5)
    assert text.count("#EXTINF") == 3 and "#EXTINF:1.500" in text


def test_crops_round_to_the_nearest_even_pixel():
    assert Rect(9.47, 467.2, 215.94, 137.96).even(1280, 720) == (216, 138, 10, 468)
    assert Rect(1279.9, 719.9, 1280.4, 720.4).even(1280, 720) == (1280, 720, 0, 0)


def test_untagged_hd_is_read_like_players_read_it():
    assert "-colorspace" in StreamInput("a.mp4", height=1080).args(0)
    assert "-colorspace" not in StreamInput("a.mp4", height=480).args(0)
    assert "-colorspace" not in StreamInput("a.m4a", has_video=False, height=1080).args(0)


@pytest.mark.parametrize("answer,hint", [
    ("ERROR: [youtube] x: Sign in to confirm you’re not a bot. Use --cookies-from-browser", "YouTube giriş istiyor"),
    ("ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate for some users.", "yaş sınırlı"),
    ("ERROR: [youtube] x: Join this channel to get access to members-only content like this video", "üyelere özel"),
    ("ERROR: [kick:vod] x: Unable to download webpage: HTTP Error 403: Forbidden", "Site isteği reddetti"),
    ("ERROR: Unable to download webpage: Failed to resolve 'kick.com'", "Siteye ulaşılamadı"),
    ("could not find chrome cookies database in '/home/x'", "tarayıcının girişi okunamadı"),
    ("ERROR: [youtube] x: Failed to extract any player response; please report this issue", "Site şu an yanıt vermiyor"),
    ("ERROR: [youtube] x: Unable to download API page: HTTP Error 429: Too Many Requests", "Site şu an yanıt vermiyor"),
    ("ERROR: something new", "Link açılamadı: something new"),
])
def test_site_errors_are_explained(answer, hint):
    assert hint in ytdlp._friendly(RuntimeError(answer))
