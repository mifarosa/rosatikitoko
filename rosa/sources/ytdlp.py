"""Reads links with yt-dlp: metadata, preview stream, HD inputs and captions."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..media.section import StreamInput

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class LinkError(RuntimeError):
    pass


class _Quiet:
    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...
    def warning(self, msg: str) -> None: ...
    def error(self, msg: str) -> None: ...


# What sites answer, most specific first. yt-dlp adds hints about cookies to some of these, so those come last.
_REASONS = [
    (r"not a bot", "YouTube giriş istiyor. Ayarlar'dan YouTube'a giriş yaptığın tarayıcıyı seç, sonra tekrar dene."),
    (r"\bage\b|age-restricted|inappropriate for some", "Bu video yaş sınırlı. Ayarlar'dan giriş yaptığın tarayıcıyı seç."),
    (r"members-only|join this channel|subscriber", "Bu video üyelere özel. Ayarlar'dan giriş yaptığın tarayıcıyı seçersen açılabilir."),
    (r"private video|video is private", "Bu video gizli."),
    (r"in your country|geo.?restrict", "Bu video bulunduğun ülkede açılmıyor."),
    (r"\bdrm\b", "Bu video kopya korumalı olduğu için kesit alınamıyor."),
    (r"unsupported url|no video formats", "Bu linkte video bulamadım. Videonun kendi sayfasının linkini yapıştır."),
    (r"not currently live|\boffline\b", "Yayın şu an kapalı. Geçmiş yayının linkini yapıştır."),
    (r"video unavailable|has been removed|does not exist|\b404\b", "Video kaldırılmış ya da link hatalı."),
    (r"cookies? database|cookie file|decrypt|dpapi|could not copy|keyring",
     "Seçtiğin tarayıcının girişi okunamadı. Tarayıcıyı tamamen kapatıp tekrar dene ya da Ayarlar'dan Firefox'u seç."),
    (r"\b403\b|cloudflare", "Site isteği reddetti. Rosa Tikitoko'yu kapatıp yeniden aç, varsa güncelleme alınır. Sonra tekrar dene."),
    (r"resolve|timed out|connection|network|tunnel", "Siteye ulaşılamadı. İnternetini kontrol et."),
]


def _friendly(exc: Exception) -> str:
    text = _ANSI.sub("", str(exc))
    for pattern, message in _REASONS:
        if re.search(pattern, text, re.IGNORECASE):
            return message
    return f"Link açılamadı: {text.removeprefix('ERROR: ')[:220]}"


def _options(cookies_browser: str) -> dict[str, Any]:
    options: dict[str, Any] = {
        "quiet": True, "no_warnings": True, "noplaylist": True, "logger": _Quiet(), "socket_timeout": 20,
        "color": "never", "extract_flat": "in_playlist", "playlist_items": "1",
    }
    try:
        import deno

        options["js_runtimes"] = {"deno": {"path": deno.find_deno_bin()}}
    except (ImportError, OSError):
        options["js_runtimes"] = {"deno": {}, "node": {}}
    if cookies_browser:
        options["cookiesfrombrowser"] = (cookies_browser,)
    return options


def extract_info(url: str, cookies_browser: str = "") -> dict[str, Any]:
    import yt_dlp

    try:
        with yt_dlp.YoutubeDL(_options(cookies_browser)) as ydl:
            info = ydl.extract_info(url, download=False)
            if info and info.get("_type") == "playlist":
                first = next(iter(info.get("entries") or []), None)
                if not first:
                    raise LinkError("Bu linkte video bulamadım.")
                info = ydl.extract_info(first.get("url") or first["webpage_url"], download=False)
            return ydl.sanitize_info(info)
    except yt_dlp.utils.YoutubeDLError as exc:
        raise LinkError(_friendly(exc)) from exc


def _has_video(f: dict) -> bool:
    return f.get("vcodec") not in (None, "none") or (f.get("vcodec") is None and bool(f.get("height")))


def _has_audio(f: dict) -> bool:
    # HLS variants often omit codecs; a missing value means unknown, "none" means absent.
    return f.get("acodec") != "none"


def _usable(f: dict) -> bool:
    return bool(f.get("url")) and f.get("ext") != "mhtml" and not f.get("has_drm") and \
        str(f.get("protocol", "")).split("+")[0] in ("http", "https", "m3u8", "m3u8_native")


def _input(f: dict, video: bool, audio: bool) -> StreamInput:
    return StreamInput(f["url"], {k: str(v) for k, v in (f.get("http_headers") or {}).items()}, video, audio,
                       f.get("height") or 0)


@dataclass
class Preview:
    kind: str  # "file", "hls" or "convert"
    inputs: list[StreamInput]


def _split(info: dict) -> tuple[list[dict], list[dict], list[dict]]:
    formats = [f for f in info.get("formats") or [info] if _usable(f)]
    muxed = [f for f in formats if _has_video(f) and _has_audio(f)]
    video = [f for f in formats if _has_video(f) and not _has_audio(f)]
    audio = [f for f in formats if not _has_video(f) and f.get("acodec") not in (None, "none")]
    return muxed, video, audio


def _codec_rank(f: dict) -> int:
    codec = str(f.get("vcodec") or "")
    return 2 if codec.startswith(("avc", "h264")) or not codec else 1 if codec.startswith("vp") else 0


def best_inputs(info: dict, max_height: int) -> list[StreamInput]:
    """HD inputs for cutting a section: the sharpest picture within the limit plus the best sound."""
    muxed, video, audio = _split(info)

    def key(f: dict) -> tuple:
        height = f.get("height") or 0
        fits = height <= max_height
        sdr = f.get("dynamic_range") in (None, "SDR")
        return (fits, height if fits else -height, sdr, f.get("fps") or 0, _codec_rank(f), f.get("tbr") or 0)

    best_muxed = max(muxed, key=key, default=None)
    best_video = max(video, key=key, default=None)
    if best_video and audio and (not best_muxed or key(best_video)[:2] > key(best_muxed)[:2]):
        default = [f for f in audio if (f.get("language_preference") or 0) >= 0] or audio
        sound = max(default, key=lambda f: (f.get("language_preference") or 0, f.get("abr") or f.get("tbr") or 0))
        return [_input(best_video, True, False), _input(sound, False, True)]
    if best_muxed:
        return [_input(best_muxed, True, True)]
    if best_video:
        return [_input(best_video, True, False)]
    raise LinkError("Bu videonun indirilebilir bir görüntüsü yok.")


def lightest_audio(info: dict) -> StreamInput | None:
    """The smallest stream that still carries sound, for scanning hours of video."""
    muxed, _, audio = _split(info)
    pool = audio or muxed
    if not pool:
        return None
    return _input(min(pool, key=lambda f: f.get("tbr") or f.get("abr") or 9e9), False, True)


def preview_source(info: dict) -> Preview:
    """Something light the browser can play straight away, without downloading the video."""
    muxed, video, audio = _split(info)
    light = [f for f in muxed if (f.get("height") or 480) <= 720 and _codec_rank(f) == 2]

    def key(f: dict) -> tuple:
        return (min(f.get("height") or 360, 480), -(f.get("tbr") or 0))

    plain = [f for f in light if str(f["protocol"]).startswith("http") and f.get("ext") == "mp4"]
    if plain:
        return Preview("file", [_input(max(plain, key=key), True, True)])
    hls = [f for f in light if "m3u8" in f["protocol"]]
    if hls:
        return Preview("hls", [_input(max(hls, key=key), True, True)])
    if video and audio:
        small = [f for f in video if (f.get("height") or 0) <= 480] or video
        picture = max(small, key=lambda f: (_codec_rank(f), min(f.get("height") or 0, 480)))
        sound = min(audio, key=lambda f: abs((f.get("abr") or 128) - 128))
        return Preview("convert", [_input(picture, True, False), _input(sound, False, True)])
    return Preview("convert", best_inputs(info, 480))


def summary(info: dict) -> dict:
    """The part of yt-dlp's answer worth keeping with the project."""
    muxed, video, _ = _split(info)
    top = max([*muxed, *video], key=lambda f: f.get("height") or 0, default={})
    return {
        "title": info.get("title") or "Adsız video",
        "duration": float(info.get("duration") or 0),
        "webpage_url": info.get("webpage_url") or info.get("original_url"),
        "site": (info.get("extractor_key") or "").lower(),
        "uploader": info.get("uploader") or info.get("channel") or "",
        "thumbnail": info.get("thumbnail"),
        "is_live": bool(info.get("is_live")),
        "width": top.get("width") or 0,
        "height": top.get("height") or 0,
        "fps": top.get("fps") or 0,
        "chapters": [{"s": c["start_time"], "e": c["end_time"], "title": c.get("title") or ""}
                     for c in info.get("chapters") or []],
        "heatmap": [round(h["value"], 3) for h in info.get("heatmap") or []],
    }


def caption_track(info: dict, language: str) -> dict | None:
    """Prefer human captions, then the automatic track in the spoken language."""
    wanted = [language] if language != "auto" else [info.get("language") or "tr"]
    for pool, suffixes in ((info.get("subtitles"), ("",)), (info.get("automatic_captions"), ("-orig", ""))):
        for lang in wanted:
            for suffix in suffixes:
                for track in (pool or {}).get(lang + suffix, []):
                    if track.get("ext") == "json3" and track.get("url"):
                        return track
    return None


def parse_json3(raw: str | bytes) -> list[dict]:
    """Words with times from YouTube's json3 caption format."""
    words: list[dict] = []
    for event in json.loads(raw).get("events", []):
        base = event.get("tStartMs", 0) / 1000
        length = event.get("dDurationMs", 0) / 1000
        segments = [s for s in event.get("segs") or [] if s.get("utf8", "").strip()]
        for i, seg in enumerate(segments):
            start = base + seg.get("tOffsetMs", 0) / 1000
            after = base + segments[i + 1].get("tOffsetMs", 0) / 1000 if i + 1 < len(segments) else 0
            end = after if after > start else base + length
            parts = seg["utf8"].split()
            step = max(end - start, 0.05) / len(parts)
            for k, part in enumerate(parts):
                words.append({"id": len(words), "s": round(start + k * step, 3),
                              "e": round(start + (k + 1) * step, 3), "w": part})
    for a, b in zip(words, words[1:]):
        a["e"] = round(max(a["s"] + 0.04, min(a["e"], b["s"])), 3)
    return words


def is_link(text: str) -> bool:
    return bool(re.match(r"^https?://\S+$", text.strip(), re.IGNORECASE))


def local_path(text: str) -> Path | None:
    cleaned = text.strip().strip("\"'")
    if cleaned.startswith("file://"):
        from urllib.request import url2pathname

        cleaned = url2pathname(cleaned[7:])
    path = Path(cleaned).expanduser()
    return path if path.is_absolute() and path.is_file() else None
