"""Speech to text with word timestamps, fully on this computer."""

from __future__ import annotations

import functools
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..media.ffmpeg import Cancelled, read_pcm

# Plain downloads continue where they stopped, report steady progress and stay inside the app's own folder.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

# Fixed versions, so a change on the site never reaches users untested. Sizes in megabytes, for progress and settings.
MODELS = {
    "large-v3-turbo": {"label": "En iyi", "repo": "dropbox-dash/faster-whisper-large-v3-turbo", "mb": 1622,
                       "version": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"},
    "medium": {"label": "Dengeli", "repo": "Systran/faster-whisper-medium", "mb": 1531,
               "version": "08e178d48790749d25932bbc082711ddcfdfbc4f"},
    "small": {"label": "Hızlı", "repo": "Systran/faster-whisper-small", "mb": 486,
              "version": "536b0662742c02347bc0e980a01041f333bce120"},
    "base": {"label": "En hızlı", "repo": "Systran/faster-whisper-base", "mb": 148,
             "version": "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"},
}
_RUNTIME_HINT = (" Microsoft'un şu paketini kurup tekrar dene: https://aka.ms/vs/17/release/vc_redist.x64.exe"
                 if sys.platform == "win32" else "")
FILES = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]
RATE = 16000
STRETCH = 900  # Seconds heard in one go, so a broadcast of many hours still fits in memory.
SEAM = 20  # Extra seconds in which to look for a pause to split at.
SURE = -0.8  # Mean log probability below which text heard without the speech filter is likely invented.

# Phrases Whisper invents over music and silence because of its training subtitles.
_INVENTED = re.compile(
    r"^\W*(?:alt\s?yazı\W*m\W*k|altyazı çeviri\b.*|izlediğiniz için teşekkür.*|.*abone olmayı.*unutmayın.*"
    r"|bir sonraki videoda görüşmek üzere.*|thank(?:s| you)(?: so much| very much)? for watching.*|please subscribe.*"
    r"|.*\bamara\.org\b.*|untertitel.*|vielen dank fürs zuschauen|sous-titr.*|subtítulos.*|субтитры.*|продолжение следует"
    r"|ترجمة نانسي قنقر)\W*$",
    re.IGNORECASE,
)


class ModelError(RuntimeError):
    pass


def _folder_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1e6


def pause_after(sound: np.ndarray, index: int) -> int:
    """The calmest point from `index` on, so that splitting there cuts no word in two."""
    step = RATE // 50
    level = np.abs(sound[index: index + (len(sound) - index) // step * step]).reshape(-1, step).mean(axis=1)
    around = np.hanning(27)[1:-1]  # Half a second in which the middle counts most.
    return index + int((np.convolve(level, around, mode="valid").argmin() + len(around) / 2) * step)


class Transcriber:
    """Loads one Whisper model at a time and keeps it warm between clips."""

    def __init__(self, models_dir: Path):
        self.dir = models_dir
        self._lock = threading.Lock()
        self._name: str | None = None
        self._model = None

    def path(self, name: str) -> Path:
        return self.dir / name

    def installed(self, name: str) -> bool:
        return (self.path(name) / "hazir").exists()

    def download(self, name: str, on_progress: Callable[[float, str], None], cancel: threading.Event) -> None:
        if self.installed(name):
            return
        from huggingface_hub import snapshot_download

        target, spec, failure = self.path(name), MODELS[name], []
        target.mkdir(parents=True, exist_ok=True)

        def fetch() -> None:
            try:
                snapshot_download(spec["repo"], revision=spec["version"], local_dir=str(target), allow_patterns=FILES)
            except Exception as exc:  # noqa: BLE001 - reported to the user below
                failure.append(exc)

        worker = threading.Thread(target=fetch, daemon=True)
        worker.start()
        while worker.is_alive():
            if cancel.is_set():
                raise Cancelled()  # The partial download resumes next time.
            done = min(_folder_mb(target), spec["mb"])
            on_progress(done / spec["mb"], f"Yapay zekâ modeli iniyor: {done:.0f} / {spec['mb']} MB (tek seferlik)")
            time.sleep(0.5)
        if failure:
            raise ModelError("Altyazı modeli indirilemedi. İnternetini kontrol edip tekrar dene.") from failure[0]
        (target / "hazir").touch()

    def _load(self, name: str, device: str = ""):
        try:
            import ctranslate2
            from faster_whisper import WhisperModel
        except (ImportError, OSError) as exc:
            raise ModelError(f"Altyazı motoru açılamadı.{_RUNTIME_HINT}") from exc

        device = device or ("cuda" if ctranslate2.get_cuda_device_count() else "cpu")
        kind = "int8_float16" if device == "cuda" else "int8"
        return WhisperModel(str(self.path(name)), device=device, compute_type=kind)

    def _get(self, name: str):
        if self._name != name:
            self._model = self._name = None  # Free the old model before loading the next one.
            self._model, self._name = self._load(name), name
        return self._model

    def run(self, source: Path, *, model: str, languages: list[str], duration: float,
            on_progress: Callable[[float, str], None], cancel: threading.Event) -> dict:
        """Words of a recording. Several languages are a question the recording answers, "auto" allows any language."""
        self.download(model, lambda p, m: on_progress(p * 0.5, m), cancel)
        rows: list[tuple] = []
        spoken: dict[str, int] = {}
        at, more = 0.0, True

        def report(t: float, what: str = "Konuşma yazıya dökülüyor") -> None:
            on_progress(min((at + t) / duration, 1.0) if duration else 0.5, what)

        while more:
            report(0.0)
            pcm = read_pcm(source, start=at, duration=STRETCH + SEAM, rate=RATE, channels=1, cancel=cancel)[:, 0]
            more = len(pcm) > (STRETCH + 1) * RATE
            if more:
                pcm = pcm[: pause_after(pcm, STRETCH * RATE)]
            found, heard = self._hear(model, pcm, languages, True, report, cancel)
            if not more and not at and not clean_words(found):
                # The speech filter also drops singing, so a clip without any words gets a second try without it.
                again = functools.partial(report, what="Bir kez daha dinleniyor")
                found, heard = self._hear(model, pcm, languages, False, again, cancel)
            rows += [(text, [(w, s + at, e + at) for w, s, e in items]) for text, items in found]
            spoken[heard] = spoken.get(heard, 0) + len(found)
            at += len(pcm) / RATE
        return {"language": max(spoken, key=spoken.get), "words": clean_words(rows)}

    def _hear(self, name: str, pcm: np.ndarray, *options) -> tuple[list[tuple], str]:
        with self._lock:
            try:
                return self._run(self._get(name), pcm, *options)
            except RuntimeError as exc:
                # CUDA cards without the matching libraries fail only on first use; fall back to the CPU.
                if not re.search(r"cuda|cublas|cudnn", str(exc), re.IGNORECASE):
                    raise
                self._model, self._name = self._load(name, "cpu"), name
                return self._run(self._model, pcm, *options)

    @staticmethod
    def _run(model, pcm, languages, speech_only, report, cancel) -> tuple[list[tuple], str]:
        from faster_whisper.vad import VadOptions

        options = {"vad_filter": speech_only, "vad_parameters": VadOptions(min_silence_duration_ms=400)}
        known = [] if "auto" in languages else [code for code in languages if code in model.supported_languages]
        if len(known) > 1:  # Weighing a few languages goes wrong far less often than an open guess.
            odds = dict(model.detect_language(pcm, **options)[2])
            known.sort(key=lambda code: -odds.get(code, 0.0))
        segments, info = model.transcribe(
            pcm, language=known[0] if known else None, word_timestamps=True, beam_size=5, condition_on_previous_text=False,
            hallucination_silence_threshold=2.0, **options,
        )
        rows = []
        for segment in segments:
            if cancel.is_set():
                raise Cancelled()
            if speech_only or segment.avg_logprob > SURE:
                rows.append((segment.text, [(w.word, w.start, w.end) for w in segment.words or []]))
            report(segment.end)
        return rows, info.language


def clean_words(rows: list[tuple[str, list[tuple[str, float, float]]]]) -> list[dict]:
    """Drop invented phrases, glue stray punctuation to its word and keep times increasing."""
    words: list[dict] = []
    for text, items in rows:
        if _INVENTED.match(text.strip()):
            continue
        for raw, start, end in items:
            label = raw.strip()
            if not label:
                continue
            joined = words and not raw.startswith(" ") and items[0][0] != raw
            if words and (joined or not re.search(r"\w", label)):
                words[-1]["w"] += label
                words[-1]["e"] = round(max(words[-1]["e"], end), 3)
                continue
            start = max(start, words[-1]["s"] + 0.02 if words else 0.0)
            words.append({"id": len(words), "s": round(start, 3), "e": round(max(end, start + 0.04), 3), "w": label})
    for a, b in zip(words, words[1:]):
        a["e"] = min(a["e"], b["s"]) if b["s"] > a["s"] else a["e"]
    return words
