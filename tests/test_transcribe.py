"""Transcription logic with a stand-in for the speech model."""

import threading
from types import SimpleNamespace

import numpy as np
import pytest

from rosa.ai import transcribe
from rosa.ai.transcribe import Transcriber, pause_after
from rosa.media.ffmpeg import run

RATE = transcribe.RATE


class Hearing:
    """Reports every beep as one word, the way the real model reports words within the sound it was given."""

    supported_languages = ["de", "en", "tr"]

    def __init__(self, sings=False):
        self.lengths, self.sings = [], sings

    def detect_language(self, pcm, **options):
        return "de", 0.6, [("de", 0.6), ("tr", 0.3), ("en", 0.1)]

    def transcribe(self, pcm, language=None, vad_filter=True, **options):
        self.lengths.append(len(pcm) / RATE)
        if self.sings and vad_filter:
            return iter(()), SimpleNamespace(language=language or "tr")
        loud = np.abs(pcm) > 0.05
        # Join the zero crossings of one beep.
        loud = np.convolve(loud, np.ones(400), mode="same") > 0
        edges = np.flatnonzero(np.diff(np.concatenate([[0], loud.astype(int), [0]])))
        words = [SimpleNamespace(word=f" bip{k}", start=a / RATE, end=b / RATE)
                 for k, (a, b) in enumerate(zip(edges[::2], edges[1::2]))]
        segments = [SimpleNamespace(text=w.word, words=[w], start=w.start, end=w.end,
                                    avg_logprob=-2.0 if w.word.endswith("1") else -0.2) for w in words]
        return iter(segments), SimpleNamespace(language=language or "ku")


def test_long_sound_is_heard_in_stretches_without_splitting_a_word(tmp_path, monkeypatch):
    # A word of 0.8 seconds in every second, with one lying right across the ten second mark. ffmpeg switches the
    # volume in steps of 64 milliseconds.
    beeps = "sine=f=300:r=16000:d=31,volume='if(lt(mod(t+0.5,1),0.8),1,0)':eval=frame"
    run(["-f", "lavfi", "-i", beeps, str(tmp_path / "uzun.wav")])
    monkeypatch.setattr(transcribe, "STRETCH", 10)
    monkeypatch.setattr(transcribe, "SEAM", 2)
    monkeypatch.setattr(Transcriber, "installed", lambda *a: True)
    model, seen = Hearing(), []
    transcriber = Transcriber(tmp_path)
    monkeypatch.setattr(transcriber, "_get", lambda name: model)
    found = transcriber.run(tmp_path / "uzun.wav", model="base", languages=["tr"], duration=31,
                            on_progress=lambda p, m: seen.append(p), cancel=threading.Event())
    assert len(model.lengths) == 3 and max(model.lengths) < 12.1 and sum(model.lengths) == pytest.approx(31, abs=0.1)
    words = found["words"]
    assert found["language"] == "tr" and [w["id"] for w in words] == list(range(32))
    for n, word in enumerate(words[1:], 1):
        assert word["s"] == pytest.approx(n - 0.5, abs=0.08) and word["e"] == pytest.approx(min(n + 0.3, 31), abs=0.08)
    assert seen == sorted(seen) and seen[-1] > 0.95


def test_a_song_gets_a_second_try_without_the_speech_filter(tmp_path, monkeypatch):
    run(["-f", "lavfi", "-i", "sine=f=300:r=16000:d=4,volume='if(lt(mod(t,1),0.5),1,0)':eval=frame", str(tmp_path / "s.wav")])
    monkeypatch.setattr(Transcriber, "installed", lambda *a: True)
    for sings, tries, heard in ((True, 2, ["bip0", "bip2", "bip3"]), (False, 1, ["bip0", "bip1", "bip2", "bip3"])):
        model, transcriber = Hearing(sings), Transcriber(tmp_path)
        monkeypatch.setattr(transcriber, "_get", lambda name, model=model: model)
        found = transcriber.run(tmp_path / "s.wav", model="base", languages=["tr"], duration=4,
                                on_progress=lambda p, m: None, cancel=threading.Event())
        assert len(model.lengths) == tries and [w["w"] for w in found["words"]] == heard  # The unsure one is left out.


@pytest.mark.parametrize("languages,heard", [
    (["en", "tr"], "tr"),  # The site says English, the settings say Turkish: the recording decides between them.
    (["en"], "en"), (["xx", "tr"], "tr"), (["en", "auto"], "ku"), (["xx"], "ku"),
])
def test_only_likely_languages_are_considered(tmp_path, monkeypatch, languages, heard):
    run(["-f", "lavfi", "-i", "sine=f=300:r=16000:d=1", str(tmp_path / "s.wav")])
    monkeypatch.setattr(Transcriber, "installed", lambda *a: True)
    transcriber = Transcriber(tmp_path)
    monkeypatch.setattr(transcriber, "_get", lambda name: Hearing())
    found = transcriber.run(tmp_path / "s.wav", model="base", languages=languages, duration=1,
                            on_progress=lambda p, m: None, cancel=threading.Event())
    assert found["language"] == heard


def test_split_point_lands_in_a_pause():
    sound = np.random.default_rng(1).normal(0, 0.1, RATE * 5).astype(np.float32)
    sound[int(3.2 * RATE): int(4.1 * RATE)] *= 0.01
    assert 3.2 < pause_after(sound, RATE) / RATE < 4.1


def test_models_are_pinned():
    for spec in transcribe.MODELS.values():
        assert len(spec["version"]) == 40 and spec["mb"] > 100
