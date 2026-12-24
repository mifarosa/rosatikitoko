"""Speech to text with word timestamps, fully on this computer."""

from __future__ import annotations

import re
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from ..media.ffmpeg import Cancelled, read_pcm

# Approximate download sizes in megabytes, used for progress and shown in settings.
MODELS = {
    "large-v3-turbo": {"label": "En iyi", "repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "mb": 1620},
    "medium": {"label": "Dengeli", "repo": "Systran/faster-whisper-medium", "mb": 1530},
    "small": {"label": "Hızlı", "repo": "Systran/faster-whisper-small", "mb": 485},
    "base": {"label": "En hızlı", "repo": "Systran/faster-whisper-base", "mb": 146},
}
_RUNTIME_HINT = (" Microsoft'un şu paketini kurup tekrar dene: https://aka.ms/vs/17/release/vc_redist.x64.exe"
                 if sys.platform == "win32" else "")
FILES = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]

# Phrases Whisper invents over music and silence because of its training subtitles.
_INVENTED = re.compile(
    r"^\W*(?:alt\s?yazı\W*m\W*k|altyazı çeviri\b.*|izlediğiniz için teşekkür(?:ler| ederim| ederiz)?"
    r"|abone olmayı(?:.*)unutmayın|bir sonraki videoda görüşmek üzere|thanks? (?:you )?for watching)\W*$",
    re.IGNORECASE,
)


class ModelError(RuntimeError):
    pass


def _folder_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1e6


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
                snapshot_download(spec["repo"], local_dir=str(target), allow_patterns=FILES)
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

    def run(self, source: Path, *, model: str, language: str, duration: float,
            on_progress: Callable[[float, str], None], cancel: threading.Event) -> dict:
        self.download(model, lambda p, m: on_progress(p * 0.5, m), cancel)
        base = 0.0
        on_progress(base, "Konuşma yazıya dökülüyor")
        pcm = read_pcm(source, rate=16000, channels=1, cancel=cancel)[:, 0]
        with self._lock:
            try:
                return self._run(self._get(model), pcm, language, duration, on_progress, cancel)
            except RuntimeError as exc:
                # CUDA cards without the matching libraries fail only on first use; fall back to the CPU.
                if not re.search(r"cuda|cublas|cudnn", str(exc), re.IGNORECASE):
                    raise
                self._model, self._name = self._load(model, "cpu"), model
                return self._run(self._model, pcm, language, duration, on_progress, cancel)

    @staticmethod
    def _run(model, pcm, language, duration, on_progress, cancel) -> dict:
        segments, info = model.transcribe(
            pcm, language=None if language == "auto" else language, word_timestamps=True, vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400}, beam_size=5, condition_on_previous_text=False,
            hallucination_silence_threshold=2.0,
        )
        rows = []
        for segment in segments:
            if cancel.is_set():
                raise Cancelled()
            rows.append((segment.text, [(w.word, w.start, w.end) for w in segment.words or []]))
            on_progress(min(segment.end / duration, 1.0) if duration else 0.5, "Konuşma yazıya dökülüyor")
        return {"language": info.language, "words": clean_words(rows)}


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
