"""Reads links with yt-dlp: metadata, preview stream, HD inputs and captions."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..media.ffmpeg import FFmpegError
from ..media.probe import ProbeError
from ..media.section import StreamInput, glimpse

SOUND = ("mp3", "m4a", "aac", "ogg", "opus", "wav", "flac", "weba")  # File types that never hold a picture.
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
    (r"player response|unable to download|\b(429|5\d\d)\b", "Site şu an yanıt vermiyor. Biraz sonra tekrar dene."),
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
            info = ydl.sanitize_info(info)
    except yt_dlp.utils.YoutubeDLError as exc:
        raise LinkError(_friendly(exc)) from exc
    _look_inside(info)
    return info


def _look_inside(info: dict) -> None:
    """Kick clips and direct links come without any details, so read them from the best stream itself."""
    formats = [f for f in info.get("formats") or [info] if _usable(f) and _has_video(f)]
    if not formats or formats[-1].get("height") and formats[-1].get("acodec"):
        return
    best = formats[-1]  # yt-dlp lists the best one last.
    try:
        found = glimpse(_input(best, True, True))
    except (FFmpegError, ProbeError):
        return  # Playing the video will tell what is wrong with it.
    plain = found.pix_fmt in ("yuv420p", "yuvj420p")  # Browsers play nothing else in H.264.
    if not best.get("vcodec"):
        best.update(vcodec=found.vcodec if plain else f"{found.pix_fmt} {found.vcodec}",
                    dynamic_range="HDR" if found.hdr else "SDR")
    best.update(width=found.width, height=found.height, fps=best.get("fps") or found.fps)
    info["duration"] = found.duration or info.get("duration")  # Kick's own number leaves out the end of a clip.
    for f in formats:
        f["acodec"] = f.get("acodec") or found.acodec or "none"


# A missing codec means that the site does not say, "none" means that there is no such track.


def _has_video(f: dict) -> bool:
    if f.get("vcodec") is None:
        return bool(f.get("height")) or f.get("acodec") is None and f.get("ext") not in SOUND
    return f["vcodec"] != "none"


def _has_audio(f: dict) -> bool:
    return f.get("acodec") != "none"


def _usable(f: dict) -> bool:
    return bool(f.get("url")) and f.get("ext") != "mhtml" and not f.get("has_drm") and \
        str(f.get("protocol", "")).split("+")[0] in ("http", "https", "m3u8", "m3u8_native")


def _input(f: dict, video: bool, audio: bool) -> StreamInput:
    return StreamInput(f["url"], {k: str(v) for k, v in (f.get("http_headers") or {}).items()}, video, audio,
                       height=f.get("height") or 0, hdr=video and not _is_sdr(f), hls="m3u8" in str(f.get("protocol", "")),
                       request_size=int((f.get("downloader_options") or {}).get("http_chunk_size") or 0))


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


def _is_sdr(f: dict) -> bool:
    return f.get("dynamic_range") in (None, "SDR")


def _codec_rank(f: dict) -> int:
    codec = str(f.get("vcodec") or "")
    return 2 if codec.startswith(("avc", "h264")) or not codec else 1 if codec.startswith("vp") else 0


def best_inputs(info: dict, max_height: int) -> list[StreamInput]:
    """HD inputs for cutting a section: the sharpest picture within the limit plus the best sound."""
    muxed, video, audio = _split(info)

    def key(f: dict) -> tuple:
        height = f.get("height") or 0
        fits = height <= max_height
        return (fits, height if fits else -height, _is_sdr(f), f.get("fps") or 0, _codec_rank(f), f.get("tbr") or 0)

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


def _lightest(info: dict) -> dict | None:
    muxed, _, audio = _split(info)
    return min(audio or muxed, key=lambda f: f.get("tbr") or f.get("abr") or 9e9, default=None)


def lightest_audio(info: dict) -> StreamInput | None:
    """The smallest stream that still carries sound, for scanning hours of video."""
    found = _lightest(info)
    return _input(found, False, True) if found else None


def preview_source(info: dict) -> Preview:
    """Something light the browser can play straight away, without downloading the video."""
    muxed, video, audio = _split(info)
    if not audio:
        muxed += video  # There is no sound anywhere that would have to be joined first.
    playable = [f for f in muxed if _codec_rank(f) == 2]
    light = [f for f in playable if (f.get("height") or 480) <= 720]
    if not light and not (video and audio):
        light = playable  # Converting would fetch the same large stream and keep the computer busy as well.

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
    page = info.get("webpage_url") or info.get("original_url") or ""
    sound = _lightest(info) or {}
    return {
        "title": info.get("title") or "Adsız video",
        "duration": float(info.get("duration") or 0),
        "webpage_url": page,
        "site": (urlsplit(page).hostname or "").removeprefix("www."),
        "uploader": info.get("uploader") or info.get("channel") or "",
        "thumbnail": info.get("thumbnail"),
        "is_live": bool(info.get("is_live")),
        "language": spoken_language(info),
        "width": top.get("width") or 0,
        "height": top.get("height") or 0,
        "fps": top.get("fps") or 0,
        "sound_bytes": round((sound.get("tbr") or 0) * 125 * float(info.get("duration") or 0)),
        "chapters": [{"s": c["start_time"], "e": c["end_time"], "title": c.get("title") or ""}
                     for c in info.get("chapters") or []],
        "heatmap": [round(h["value"], 3) for h in info.get("heatmap") or []],
    }


def spoken_language(info: dict) -> str:
    """Two-letter code of the language the site says is spoken, or an empty string."""
    return str(info.get("language") or "").lower().split("-")[0]


def caption_track(info: dict, language: str) -> dict | None:
    """Prefer human captions, then the automatic track in the spoken language."""
    if language == "auto":
        language = spoken_language(info) or "tr"
    human, automatic = info.get("subtitles") or {}, info.get("automatic_captions") or {}
    regional = [human[name] for name in human if name.startswith(f"{language}-")]
    for tracks in (human.get(language), *regional, automatic.get(f"{language}-orig"), automatic.get(language)):
        for track in tracks or []:
            if track.get("ext") == "json3" and track.get("url"):
                return track
    return None


def _said(segment: dict) -> str:
    """Spoken part of a caption segment, without marks like [Müzik] and ♪."""
    return re.sub(r"\[[^\]]*\]|[♪♫]", " ", segment.get("utf8", "")).strip()


def parse_json3(raw: str | bytes) -> list[dict]:
    """Words with times from YouTube's json3 caption format."""
    words: list[dict] = []
    for event in json.loads(raw).get("events", []):
        base = event.get("tStartMs", 0) / 1000
        length = event.get("dDurationMs", 0) / 1000
        segments = [s for s in event.get("segs") or [] if _said(s)]
        for i, seg in enumerate(segments):
            start = base + seg.get("tOffsetMs", 0) / 1000
            after = base + segments[i + 1].get("tOffsetMs", 0) / 1000 if i + 1 < len(segments) else 0
            end = after if after > start else base + length
            parts = _said(seg).split()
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
