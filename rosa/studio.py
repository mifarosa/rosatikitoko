"""Application logic: ties sources, AI, rendering and storage together. No HTTP in here."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import re
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

import httpx
import numpy as np

from .ai import claude, faces, highlights
from .ai.transcribe import Transcriber
from .captions.styles import default_edit
from .config import Settings, write_json
from .jobs import Job, Jobs
from .media import audio, section
from .media.ffmpeg import FFmpegError, measure, run
from .media.framing import WIDTH, split_cells
from .media.probe import probe, standard_rate
from .media.render import render
from .media.section import StreamInput
from .sources import hls, listen, ytdlp
from .sources.stream import Converter, Relay, UpstreamError
from .store import NotFound, Store, new_id

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".ts", ".m4v", ".mpg", ".mpeg", ".wmv"}
PEAKS = 100  # Waveform buckets per second in the editor.
SCAN = 20  # Buckets per second for whole videos.
LINK_LIFETIME = 3 * 3600  # Stream addresses expire after a few hours.


class StudioError(RuntimeError):
    pass


def safe_name(text: str, limit: int = 70) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", text)
    return re.sub(r"\s+", " ", cleaned).strip(" .")[:limit].strip(" .") or "klip"


def suggest_mode(media: dict, found: dict) -> str:
    """A sensible first framing: split for streams with a webcam, follow the face when someone talks to camera."""
    if media["width"] <= media["height"] * 0.7:
        return "fill"  # Already vertical.
    if found["cam"]:
        return "split"
    return "track" if found["coverage"] >= 0.5 else "fill"


def edit_stamp(clip: dict) -> str:
    """Fingerprint of everything that affects the rendered video, to tell whether an export is still current."""
    parts = [clip["edit"], clip["words"], clip["media"], clip["faces"] if clip["edit"]["layout"]["mode"] == "track" else 0]
    return hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


class Studio:
    def __init__(self, settings: Settings, notify: Callable[[str, dict], None]):
        self.settings = settings
        self.notify = notify
        self.store = Store(settings.projects_dir)
        self.jobs = Jobs(notify)
        self.relay = Relay()
        self.converter = Converter()
        self.transcriber = Transcriber(settings.models_dir)
        self._link_lock = threading.Lock()
        self._levels_lock = threading.Lock()
        self._claude_login = False
        self._recover()
        # Loading the SDK takes a moment, so the page does not wait for this.
        threading.Thread(target=self._look_for_claude, daemon=True).start()

    def _recover(self) -> None:
        """Work interrupted by closing the app must not stay "running" forever."""
        for project in self.store.list():
            if any(c["status"] == "preparing" or c["words_state"] == "running" for c in project["clips"]):
                def fix(p: dict) -> None:
                    for clip in p["clips"]:
                        if clip["status"] == "preparing":
                            clip.update(status="failed", error="Uygulama kapandığı için yarım kaldı.")
                        if clip["words_state"] == "running":
                            clip["words_state"] = "ready" if clip["words"] else "none"
                self.store.change(project["id"], fix)

    # Projects ---------------------------------------------------------------------------------------------------

    def open_input(self, text: str) -> dict:
        """Start a project from a link or a local path."""
        text = text.strip()
        if ytdlp.is_link(text):
            return self._open_link(text)
        path = ytdlp.local_path(text)
        if path:
            return self.open_file(path)
        raise StudioError("Bir video linki ya da bilgisayarındaki bir videonun tam yolunu yapıştır.")

    def _open_link(self, url: str) -> dict:
        info = ytdlp.extract_info(url, self.settings["cookies_browser"])
        source = ytdlp.summary(info)
        if source["is_live"]:
            raise StudioError("Bu yayın şu an canlı. Bittikten sonra geçmiş yayın linkiyle dene.")
        if not source["duration"]:
            source["duration"] = measure(ytdlp.best_inputs(info, 480)[0].args(0))
        if not source["duration"]:
            raise StudioError("Videonun süresi okunamadı. Videoyu indirip dosya olarak aç.")
        for project in self.store.list():
            if project["source"].get("webpage_url") == source["webpage_url"]:
                self._save_info(project["id"], info)

                def refresh(p: dict) -> None:
                    # A recording can still change after the broadcast. Its sound is heard again then.
                    p["scanned"] = p["scanned"] and abs(p["source"]["duration"] - source["duration"]) < 1
                    p["source"].update(source)

                return self.store.change(project["id"], refresh)
        project = self.store.create({"kind": "link", "url": url, **source})
        self._save_info(project["id"], info)
        return project

    def open_file(self, path: Path, title: str | None = None) -> dict:
        info = probe(path)
        if info.duration < 1:
            raise StudioError("Bu video kesit almak için çok kısa.")
        for project in self.store.list():
            if project["source"].get("path") == str(path):
                return self.store.change(project["id"], lambda p: None)
        project = self.store.create({
            "kind": "file", "path": str(path), "title": title or path.stem, "site": "", "uploader": "",
            "thumbnail": None, "chapters": [], "heatmap": [], **info.as_dict(), "playable": info.browser_playable,
        })
        self.scan(project["id"], automatic=True)
        return project

    def adopt_upload(self, temp: Path, name: str) -> dict:
        """Move a finished upload into its own project folder."""
        info = probe(temp)
        suffix = Path(name).suffix.lower()
        suffix = suffix if suffix in VIDEO_EXT else ".mp4"
        project = self.store.create({"kind": "file", "path": "", "title": safe_name(Path(name).stem, 120), "site": "",
                                     "uploader": "", "thumbnail": None, "chapters": [], "heatmap": [],
                                     **info.as_dict(), "playable": info.browser_playable})
        target = self.store.folder(project["id"]) / f"kaynak{suffix}"
        shutil.move(str(temp), target)
        project = self.store.change(project["id"], lambda p: p["source"].update(path=str(target)))
        self.scan(project["id"], automatic=True)
        return project

    def delete_project(self, pid: str) -> None:
        self.jobs.cancel_for(pid)
        self.relay.forget(pid)
        self.store.delete(pid)
        self.notify("project", {"id": pid})

    def _save_info(self, pid: str, info: dict) -> None:
        write_json(self.store.folder(pid) / "kaynak.json", {"at": time.time(), "info": info})

    def _saved_info(self, pid: str) -> dict | None:
        """The site's last answer, unless its stream addresses are about to expire."""
        file = self.store.folder(pid) / "kaynak.json"
        saved = json.loads(file.read_text("utf-8")) if file.exists() else {"at": 0}
        return saved["info"] if time.time() - saved["at"] < LINK_LIFETIME else None

    def link_info(self, pid: str, *, fresh: bool = False) -> dict:
        with self._link_lock:
            info = None if fresh else self._saved_info(pid)
            if info is None:
                info = ytdlp.extract_info(self.store.get(pid)["source"]["url"], self.settings["cookies_browser"])
                self._save_info(pid, info)
            return info

    def _from_site(self, pid: str, use: Callable[[dict], object], report: Callable[[float, str], None]):
        """Do something with a link's stream addresses. They can expire, so a refusal gets one try with new ones."""
        try:
            return use(self.link_info(pid))
        except (FFmpegError, UpstreamError):
            report(0.0, "Bağlantı yenileniyor")
            return use(self.link_info(pid, fresh=True))

    # Preview ----------------------------------------------------------------------------------------------------

    def preview(self, pid: str, *, fresh: bool = False) -> ytdlp.Preview:
        source = self.store.get(pid)["source"]
        if source["kind"] == "link":
            return ytdlp.preview_source(self.link_info(pid, fresh=fresh))
        path = Path(source["path"])
        if not path.exists():
            raise StudioError("Video dosyası yerinde yok. Taşıdıysan yeniden aç.")
        return ytdlp.Preview("file" if source["playable"] else "convert", [self._file(source)])

    @staticmethod
    def _file(source: dict) -> StreamInput:
        return StreamInput(source["path"], has_audio=bool(source["acodec"]), height=source["height"],
                           hdr=bool(source.get("hdr")))

    def cover_input(self, pid: str) -> list[str]:
        """Where ffmpeg finds a cover for a video whose site has none. Not worth asking the site again."""
        source = self.store.get(pid)["source"]
        info = None if source["kind"] == "file" else self._saved_info(pid)
        if source["kind"] == "link" and info is None:
            raise StudioError("Kapak yok.")
        stream = ytdlp.preview_source(info).inputs[0] if info else self._file(source)
        return stream.args(source["duration"] * 0.1)

    def preview_segment(self, pid: str, index: int) -> Path:
        source = self.store.get(pid)["source"]
        return self.converter.segment(self.store.folder(pid) / "onizleme", self.preview(pid).inputs, index,
                                      source["duration"])

    # Whole-video analysis ---------------------------------------------------------------------------------------

    def scan(self, pid: str, *, automatic: bool = False) -> Job:
        """Loudness curve and captions of the whole source, then moment suggestions."""
        source = self.store.get(pid)["source"]

        def work(job: Job, report) -> None:
            folder = self.store.folder(pid)
            options = {"duration": source["duration"], "cancel": job.cancel,
                       "on_progress": lambda p: report(0.05 + 0.9 * p, "Ses taranıyor")}
            words = self.source_words(pid)

            def loudness(info: dict) -> np.ndarray:
                stream = ytdlp.lightest_audio(info)
                if stream is None:
                    return np.zeros(0, np.float32)
                levels = listen.loudness(stream, SCAN, **options) if stream.hls else None
                return audio.peaks(stream, SCAN, **options) if levels is None else levels

            if source["kind"] == "link":
                report(0.02, "Hazır altyazı aranıyor")
                if not words:
                    words = self._site_captions(self.link_info(pid), self._languages(pid)[0])
                    write_json(folder / "konusma.json", words)
                if words or source["heatmap"]:  # These are here at once, while the sound can take a minute.
                    self._suggest(pid, np.zeros(0, np.float32), words, done=False)
                levels = self._from_site(pid, loudness, report)
            elif source["acodec"]:
                levels = audio.peaks(StreamInput(source["path"]), SCAN, **options)
            else:
                levels = np.zeros(0, np.float32)
            self._save_levels(pid, levels)
            self._suggest(pid, levels, words)

        lane = "light" if source["kind"] == "file" else "net"
        return self.jobs.start(lane, "scan", "Video taranıyor", pid, None, work)

    @staticmethod
    def _sound(info: dict) -> StreamInput:
        stream = ytdlp.lightest_audio(info)
        if stream is None:
            raise StudioError("Bu videoda ses yok.")
        return stream

    def _languages(self, pid: str) -> list[str]:
        """What may be spoken in a video: the user's choice for it, or else the site's word and the general setting."""
        project = self.store.get(pid)
        if project.get("language"):
            return [project["language"]]
        return list(dict.fromkeys(filter(None, [project["source"].get("language"), self.settings["language"]])))

    @staticmethod
    def _site_captions(info: dict, language: str) -> list[dict]:
        """Captions the site already has. They are a bonus, so a refusal only means doing without them."""
        track = ytdlp.caption_track(info, language)
        if not track:
            return []
        try:
            reply = httpx.get(track["url"], timeout=30, follow_redirects=True)
            return ytdlp.parse_json3(reply.content) if reply.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            return []

    def source_words(self, pid: str) -> list[dict]:
        file = self.store.folder(pid) / "konusma.json"
        return json.loads(file.read_text("utf-8")) if file.exists() else []

    def source_levels(self, pid: str) -> np.ndarray:
        """Loudness of the whole source. NaN marks what the scan of a long broadcast skipped."""
        file = self.store.folder(pid) / "ses.npy"
        return np.load(file) if file.exists() else np.zeros(0, np.float32)

    def _save_levels(self, pid: str, levels: np.ndarray) -> None:
        partial = self.store.folder(pid) / "ses.part.npy"
        np.save(partial, levels)
        partial.replace(partial.with_name("ses.npy"))

    def levels_between(self, pid: str, start: float, end: float) -> dict:
        """Loudness of the stretch the user is looking at, after listening to whatever the scan skipped there."""
        with self._levels_lock:
            levels = self.source_levels(pid)
            a, b = max(0, int(start * SCAN)), int(end * SCAN) + 1
            if np.isnan(levels[a:b]).any():
                self._from_site(pid, lambda info: listen.complete(self._sound(info), SCAN, levels, start, end), lambda *_: None)
                self._save_levels(pid, levels)
        top = audio.loudest(levels)
        return {"start": a / SCAN, "data": base64.b64encode(audio.as_bytes(audio.bridge(levels)[a:b], top)).decode()}

    def _suggest(self, pid: str, levels: np.ndarray, words: list[dict], *, done: bool = True) -> None:
        source = self.store.get(pid)["source"]
        found = highlights.from_heatmap(source["heatmap"], source["duration"], words)
        taken = [(m["s"], m["e"]) for m in found]
        for moment in highlights.from_audio(audio.bridge(levels), SCAN, source["duration"], words):
            if all(moment["e"] <= a or moment["s"] >= b for a, b in taken):
                found.append(moment)

        def apply(p: dict) -> None:
            keep = [m for m in p.get("moments", []) if m.get("by") == "claude"]
            p["moments"] = keep + [{**m, "by": "sinyal"} for m in found[:10]]
            p["scanned"] = done
            p["has_words"] = bool(words)
        self.store.change(pid, apply)
        self.notify("project", {"id": pid})

    def transcribe_source(self, pid: str) -> Job:
        """Slow path for videos without captions: transcribe everything locally."""
        source = self.store.get(pid)["source"]

        def work(job: Job, report) -> None:
            folder = self.store.folder(pid)
            path = Path(source["path"]) if source["kind"] == "file" else folder / "ses.m4a"
            partial = folder / "ses.part.m4a"

            def fetch(info: dict) -> None:
                stream = self._sound(info)
                options = {"on_progress": lambda p: report(0.2 * p, "Ses iniyor"), "cancel": job.cancel}
                if not (stream.hls and listen.record(stream, partial, **options)):
                    run([*stream.args(0), "-vn", "-map", "0:a:0", "-ac", "1", "-c:a", "aac", "-b:a", "64k",
                         str(partial)], duration=source["duration"], **options)

            if source["kind"] == "link" and not path.exists():
                report(0.01, "Ses iniyor")
                self._from_site(pid, fetch, report)
                partial.replace(path)
            result = self.transcriber.run(path, model=self.settings["whisper_model"], languages=self._languages(pid),
                                          duration=source["duration"], on_progress=lambda p, m: report(0.2 + 0.8 * p, m),
                                          cancel=job.cancel)
            write_json(folder / "konusma.json", result["words"])
            self._suggest(pid, self.source_levels(pid), result["words"])

        return self.jobs.start("ai", "transcribe_source", "Tüm konuşma yazıya dökülüyor", pid, None, work)

    def claude_moments(self, pid: str) -> Job:
        key = self._claude_key()
        project = self.store.get(pid)
        words = self.source_words(pid)
        if not words:
            raise StudioError("Önce videonun konuşması gerekiyor. 'Konuşmayı yazıya dök' ile başla.")

        def work(job: Job, report) -> None:
            report(0.1, "Claude en iyi anları seçiyor")
            found = claude.find_moments(key, self.settings["claude_model"], project["source"]["title"], words,
                                        project["source"]["duration"])

            def apply(p: dict) -> None:
                rest = [m for m in p.get("moments", []) if m.get("by") != "claude"]
                p["moments"] = [{**m, "by": "claude"} for m in found] + rest
            self.store.change(pid, apply)
            self.notify("project", {"id": pid})

        return self.jobs.start("ai", "moments", "Claude anları seçiyor", pid, None, work)

    def _look_for_claude(self) -> None:
        if claude.signed_in():
            self._claude_login = True
            self.notify("settings", {})

    @property
    def claude_ready(self) -> bool:
        return self._claude_login or bool(self.settings["anthropic_api_key"])

    def _claude_key(self) -> str:
        """The saved key, or an empty string when this computer has a Claude sign-in of its own."""
        if not self.claude_ready:
            raise StudioError("Bunun için Ayarlar'a Claude API anahtarını eklemen gerekiyor.")
        return self.settings["anthropic_api_key"]

    # Clips ------------------------------------------------------------------------------------------------------

    def create_clip(self, pid: str, start: float, end: float, title: str = "") -> dict:
        source = self.store.get(pid)["source"]
        end = min(end, source["duration"])
        if end - start < 1:
            raise StudioError("Kesit en az 1 saniye olmalı.")
        edit, inherited = self._starting_edit(pid)
        if title:
            edit["title"].update(on=True, text=title)
        clip = {"id": new_id(), "name": title, "start": start, "end": end, "created": time.time(),
                "status": "preparing", "error": "", "media": None, "edit": edit, "words": [], "language": "",
                "words_state": "none", "faces": [], "cam": None, "faces_done": False, "exports": [],
                "auto_mode": not inherited, "auto_cam": not inherited, "post": {"caption": "", "hashtags": []}}

        def add(p: dict) -> None:
            clip["name"] = clip["name"] or f"Klip {len(p['clips']) + 1}"
            p["clips"].append(clip)
        self.store.change(pid, add)
        self.prepare_clip(pid, clip["id"])
        return self.store.clip(pid, clip["id"])

    def _starting_edit(self, pid: str) -> tuple[dict, bool]:
        """New clips reuse the look of the last one. Framing carries over only within the same video."""
        edit, last = default_edit(), self.settings["last_edit"]
        inherited = bool(last) and last.get("project") == pid
        if last:
            for part in ("captions", "handle", "audio"):
                edit[part] = last.get(part, edit[part])
            edit["title"] = {**edit["title"], **last.get("title", {}), "text": "", "on": False}
            if inherited:
                edit["layout"] = last["layout"]
        if self.settings["handle"] and not edit["handle"]["text"]:
            edit["handle"]["text"] = self.settings["handle"]
        return edit, inherited

    def prepare_clip(self, pid: str, cid: str) -> Job:
        project, clip = self.store.get(pid), self.store.clip(pid, cid)
        source = project["source"]
        self._patch(pid, cid, status="preparing", error="")

        def cut(job: Job, report, inputs: list[StreamInput]) -> dict:
            a, b = section.padded_range(clip["start"], clip["end"], source["duration"])
            rate = standard_rate(source["fps"])
            folder = self.store.clip_folder(pid, cid)
            out, fetched = folder / "calisma.mp4", 0.0

            def fetching(p: float) -> None:
                nonlocal fetched
                fetched = 0.4
                report(fetched * p, "Kesit iniyor")

            with hls.nearby(inputs, a, b, folder / "parcalar", on_progress=fetching, cancel=job.cancel) as near:
                section.extract(near, a, b, out, fps=rate, max_height=self.settings["max_height"], cancel=job.cancel,
                                on_progress=lambda p: report(fetched + (1 - fetched) * p, "Kesit hazırlanıyor"))
            info = probe(out)
            return {"offset": round(a, 3), "duration": info.duration, "width": info.width, "height": info.height,
                    "fps": str(rate), "fps_exact": float(rate), "version": int(time.time())}

        def work(job: Job, report) -> None:
            report(0.0, "Kesit hazırlanıyor")
            if source["kind"] == "link":
                limit = self.settings["max_height"]
                media = self._from_site(pid, lambda info: cut(job, report, ytdlp.best_inputs(info, limit)), report)
            else:
                media = cut(job, report, [self._file(source)])

            def ready(c: dict) -> None:
                c.update(status="ready", media=media, faces_done=False)
                c["edit"].update({"in": round(c["start"] - media["offset"], 3),
                                  "out": round(min(c["end"] - media["offset"], media["duration"]), 3), "cuts": []})
            levels = audio.peaks(StreamInput(str(self.clip_media(pid, cid))), PEAKS, cancel=job.cancel)
            np.save(self.store.clip_folder(pid, cid) / "ses.npy", levels)
            self._change_clip(pid, cid, ready)
            self.transcribe_clip(pid, cid)
            self.find_faces(pid, cid)

        return self.jobs.start("net", "section", "Kesit hazırlanıyor", pid, cid, work,
                               lambda reason: self._stopped(pid, cid, lambda c: c.update(status="failed", error=reason)))

    def clip_media(self, pid: str, cid: str) -> Path:
        return self.store.clip_folder(pid, cid) / "calisma.mp4"

    def clip_levels(self, pid: str, cid: str) -> np.ndarray:
        file = self.store.clip_folder(pid, cid) / "ses.npy"
        return np.load(file) if file.exists() else np.zeros(0, np.float32)

    def _ready_clip(self, pid: str, cid: str) -> dict:
        clip = self.store.clip(pid, cid)
        if clip["status"] != "ready":
            raise StudioError("Kesit henüz hazır değil.")
        return clip

    def transcribe_clip(self, pid: str, cid: str, language: str = "") -> Job:
        clip = self._ready_clip(pid, cid)
        if language:  # Later clips of the same video are in the same language.
            self.store.change(pid, lambda p: p.update(language=language))
        self._patch(pid, cid, words_state="running")

        def work(job: Job, report) -> None:
            result = self.transcriber.run(
                self.clip_media(pid, cid), model=self.settings["whisper_model"], languages=self._languages(pid),
                duration=clip["media"]["duration"], on_progress=report, cancel=job.cancel)
            self._patch(pid, cid, words=result["words"], language=result["language"], words_state="ready")

        def stopped(c: dict) -> None:
            c["words_state"] = "ready" if c["words"] else "failed"  # Captions from an earlier run stay in use.

        return self.jobs.start("ai", "transcribe", "Altyazı çıkarılıyor", pid, cid, work,
                               lambda _: self._stopped(pid, cid, stopped))

    def find_faces(self, pid: str, cid: str) -> Job:
        clip = self._ready_clip(pid, cid)
        media = clip["media"]

        def work(job: Job, report) -> None:
            cam_h, _ = split_cells(clip["edit"]["layout"]["split"]["ratio"])
            found = faces.analyse(self.clip_media(pid, cid), media["width"], media["height"], media["duration"],
                                  cam_aspect=WIDTH / cam_h, cancel=job.cancel,
                                  on_progress=lambda p: report(p, "Yüzler bulunuyor"))

            def apply(c: dict) -> None:
                c.update(faces=found["path"], cam=found["cam"], faces_done=True)
                layout = c["edit"]["layout"]
                if found["cam"] and c["auto_cam"]:
                    layout["split"]["cam"] = found["cam"]
                if c["auto_mode"]:
                    layout["mode"] = suggest_mode(media, found)
            self._change_clip(pid, cid, apply)

        return self.jobs.start("light", "faces", "Yüzler bulunuyor", pid, cid, work)

    def update_clip(self, pid: str, cid: str, values: dict) -> dict:
        def apply(c: dict) -> None:
            if "edit" in values:
                # Once the user picks a framing, analysis results no longer change it.
                old, new = c["edit"]["layout"], values["edit"]["layout"]
                c["auto_mode"] = c["auto_mode"] and old["mode"] == new["mode"]
                c["auto_cam"] = c["auto_cam"] and old["split"]["cam"] == new["split"]["cam"]
            c.update(values)
        clip = self._change_clip(pid, cid, apply, quiet=True)
        if "edit" in values:
            edit = values["edit"]
            keep = {k: edit[k] for k in ("layout", "captions", "handle", "audio", "title")}
            self.settings.update({"last_edit": {**keep, "project": pid}})
        return clip

    def remove_silence(self, pid: str, cid: str) -> list[list[float]]:
        clip = self._ready_clip(pid, cid)
        return highlights.silences(self.clip_levels(pid, cid), PEAKS, clip["words"], clip["edit"]["in"], clip["edit"]["out"])

    def write_post(self, pid: str, cid: str) -> dict:
        key = self._claude_key()
        clip = self._ready_clip(pid, cid)
        if not clip["words"]:
            raise StudioError("Bu klipte konuşma bulunamadı, metin yazılamaz.")
        a, b = clip["edit"]["in"], clip["edit"]["out"]
        spoken = [w for w in clip["words"] if w["e"] > a and w["s"] < b]
        return claude.write_post(key, self.settings["claude_model"], self.store.get(pid)["source"]["title"], spoken)

    def delete_clip(self, pid: str, cid: str) -> None:
        self.store.clip(pid, cid)
        self.jobs.cancel_for(pid, cid)
        self.store.change(pid, lambda p: p.update(clips=[c for c in p["clips"] if c["id"] != cid]))
        shutil.rmtree(self.store.clip_folder(pid, cid), ignore_errors=True)
        self.notify("project", {"id": pid})

    # Export -----------------------------------------------------------------------------------------------------

    def export(self, pid: str, cid: str) -> Job:
        project, clip = self.store.get(pid), self._ready_clip(pid, cid)
        if clip["edit"]["captions"]["on"] and clip["words_state"] == "running":
            raise StudioError("Altyazı hâlâ çıkarılıyor. Bitince dışa aktar ya da altyazıyı kapat.")

        def work(job: Job, report) -> None:
            base = safe_name(f"{clip['name']} - {project['source']['title']}")
            folder = self.settings.exports_dir
            out, n = folder / f"{base}.mp4", 2
            while out.exists():
                out, n = folder / f"{base} ({n}).mp4", n + 1
            started, stamp = time.time(), edit_stamp(clip)
            length = render(self.clip_media(pid, cid), clip["media"], clip["edit"], clip["words"],
                            clip["language"] or "tr", clip["faces"], out, encoder=self.settings["encoder"],
                            on_progress=lambda p: report(p, "Video hazırlanıyor"), cancel=job.cancel)
            item = {"id": new_id(), "file": str(out), "name": out.name, "created": time.time(),
                    "duration": round(length, 2), "size": out.stat().st_size, "took": round(time.time() - started, 1),
                    "stamp": stamp}
            self._change_clip(pid, cid, lambda c: c["exports"].insert(0, item))

        return self.jobs.start("render", "export", "Video hazırlanıyor", pid, cid, work)

    def export_file(self, pid: str, cid: str, eid: str) -> Path:
        for item in self.store.clip(pid, cid)["exports"]:
            if item["id"] == eid:
                path = Path(item["file"])
                if path.exists():
                    return path
                raise StudioError("Bu video klasörden silinmiş. Yeniden dışa aktar.")
        raise StudioError("Dışa aktarılan video bulunamadı.")

    # Helpers ----------------------------------------------------------------------------------------------------

    def _change_clip(self, pid: str, cid: str, apply: Callable[[dict], None], *, quiet: bool = False) -> dict:
        clip = self.store.change_clip(pid, cid, apply)
        if not quiet:
            self.notify("clip", {"project": pid, "clip": cid})
        return clip

    def _patch(self, pid: str, cid: str, **values) -> dict:
        return self._change_clip(pid, cid, lambda c: c.update(values))

    def _stopped(self, pid: str, cid: str, apply: Callable[[dict], None]) -> None:
        """Note on the clip that its work ended early. The clip itself may be gone by then."""
        with contextlib.suppress(NotFound):
            self._change_clip(pid, cid, apply)

    @staticmethod
    def levels_payload(levels: np.ndarray, rate: int) -> dict:
        return {"rate": rate, "partial": bool(np.isnan(levels).any()),
                "data": base64.b64encode(audio.as_bytes(audio.bridge(levels))).decode()}

    def close(self) -> None:
        self.jobs.shutdown()

