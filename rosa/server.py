"""HTTP layer: a local API plus the static web app."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import tempfile
import threading
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import __version__
from .ai.claude import MODELS as CLAUDE_MODELS
from .ai.claude import CHAT_SUFFIX, ClaudeError, moments_prompt
from .ai.transcribe import MODELS as WHISPER_MODELS
from .captions.ass import build_script
from .captions.fonts import FONTS
from .captions.styles import PRESETS
from .captions.text import flagged
from .config import FONTS_DIR, WEB_DIR, Settings
from .media.ffmpeg import FFmpegError, run
from .media.probe import ProbeError
from .media.render import clip_timeline
from .schema import CaptionPreview, ClipPatch, NewClip, NewProject, SettingsPatch, Speech
from .share import desktop, phone
from .sources.stream import UpstreamError
from .sources.ytdlp import LinkError
from .store import NotFound
from .studio import PEAKS, SCAN, Studio, StudioError, edit_stamp

log = logging.getLogger("rosa")
COOKIE = "rosa"


class Hub:
    """Fans out updates from worker threads to every open browser tab."""

    def __init__(self) -> None:
        self._queues: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def attach(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish(self, kind: str, data: dict) -> None:
        if self._loop and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._spread, kind, data)

    def _spread(self, kind: str, data: dict) -> None:
        for queue in self._queues:
            if queue.qsize() < 500:
                queue.put_nowait((kind, data))

    async def stream(self, request: Request):
        queue: asyncio.Queue = asyncio.Queue()
        self._queues.add(queue)
        try:
            yield "retry: 1500\n\n"
            while not await request.is_disconnected():
                try:
                    kind, data = await asyncio.wait_for(queue.get(), 15)
                    yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                except TimeoutError:
                    yield ": ping\n\n"
        finally:
            self._queues.discard(queue)


def _is_loopback(host: str) -> bool:
    return host in ("127.0.0.1", "::1", "::ffff:127.0.0.1", "testclient")


def public_clip(clip: dict) -> dict:
    stamp = edit_stamp(clip)
    exports = [{**{k: v for k, v in e.items() if k not in ("file", "stamp")}, "current": e.get("stamp") == stamp}
               for e in clip["exports"] if Path(e["file"]).exists()]
    return {**clip, "exports": exports}


def public_project(project: dict, *, brief: bool = False) -> dict:
    source = {k: v for k, v in project["source"].items() if k not in ("path", "url")}
    out = {**project, "source": source}
    if brief:
        out["source"] = {k: v for k, v in source.items() if k not in ("heatmap", "chapters")}
        out.pop("moments", None)
        out["clips"] = [{"id": c["id"], "name": c["name"], "status": c["status"], "exports": len(c["exports"]),
                         "length": round(c["end"] - c["start"], 1)} for c in project["clips"]]
    else:
        out["clips"] = [public_clip(c) for c in project["clips"]]
    return out


def create_app(settings: Settings | None = None, *, port: int = 8765) -> FastAPI:
    settings = settings or Settings()
    hub = Hub()
    studio = Studio(settings, hub.publish)
    key = settings["lan_token"]
    cookie_value = hashlib.sha256(f"rosa:{key}".encode()).hexdigest()
    thumbs_lock = threading.Semaphore(2)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        hub.attach(asyncio.get_running_loop())
        yield
        studio.close()
        await studio.relay.close()

    app = FastAPI(title="Rosa Tikitoko", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.studio = studio

    # Access control ---------------------------------------------------------------------------------------------

    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = urlsplit(f"//{request.headers.get('host', '')}").hostname or ""
        allowed = {"localhost", "127.0.0.1", "::1", "testserver", phone.lan_address() or "localhost"}
        # A foreign Host header means DNS rebinding: some website is trying to reach this app.
        if host not in allowed:
            return JSONResponse({"detail": "Bu adresten erişim kapalı."}, 403)
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Başka bir siteden gelen istek engellendi."}, 403)
        if request.headers.get("sec-fetch-site") == "cross-site" and request.url.path.startswith("/api"):
            return JSONResponse({"detail": "Başka bir siteden gelen istek engellendi."}, 403)
        client = request.client.host if request.client else ""
        if not _is_loopback(client):
            given = request.query_params.get("anahtar", "")
            if given and hmac.compare_digest(given.encode(), key.encode()):
                clean = request.url.remove_query_params("anahtar")
                reply = RedirectResponse(clean.path + (f"?{clean.query}" if clean.query else ""), 303)
                reply.set_cookie(COOKIE, cookie_value, max_age=180 * 86400, httponly=True, samesite="lax")
                return reply
            if not hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), cookie_value.encode()):
                return HTMLResponse("<meta charset=utf-8><meta name=viewport content='width=device-width'>"
                                    "<p style='font:18px system-ui;padding:2rem'>Bilgisayardaki Rosa Tikitoko'da "
                                    "“Telefonda aç” düğmesine bas ve çıkan kodu bu telefonla okut.</p>", 401)
        reply = await call_next(request)
        reply.headers.setdefault("X-Content-Type-Options", "nosniff")
        reply.headers.setdefault("Referrer-Policy", "same-origin")
        if request.url.path.startswith("/api") and "cache-control" not in reply.headers:
            reply.headers["Cache-Control"] = "no-store"
        elif not request.url.path.startswith("/api"):
            reply.headers.setdefault("Cache-Control", "no-cache")
        return reply

    @app.exception_handler(NotFound)
    async def missing(_: Request, __: NotFound):
        return JSONResponse({"detail": "Bu kayıt artık yok."}, 404)

    async def explain(_: Request, exc: Exception):
        return JSONResponse({"detail": str(exc)}, 400)

    for kind in (StudioError, LinkError, ProbeError, FFmpegError, UpstreamError, ClaudeError, desktop.DialogError):
        app.add_exception_handler(kind, explain)

    def local_only(request: Request) -> None:
        if not _is_loopback(request.client.host if request.client else ""):
            raise HTTPException(403, "Bu işlem yalnızca bilgisayardan yapılabilir.")

    # General ----------------------------------------------------------------------------------------------------

    @app.get("/api/state")
    def state(request: Request):
        address = phone.lan_address()
        return {
            "version": __version__, "settings": settings.public(), "jobs": studio.jobs.active(),
            "local": _is_loopback(request.client.host if request.client else ""), "can_pick": desktop.can_pick(),
            "phone": bool(address), "exports_dir": str(settings.exports_dir),
            "presets": PRESETS, "fonts": {name: f"/fonts/{file}" for name, file in FONTS.items()},
            "whisper": {k: {**v, "installed": studio.transcriber.installed(k)} for k, v in WHISPER_MODELS.items()},
            "claude": CLAUDE_MODELS, "claude_ready": studio.claude_ready,
        }

    @app.get("/api/events")
    async def events(request: Request):
        return StreamingResponse(hub.stream(request), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.patch("/api/settings")
    def change_settings(patch: SettingsPatch):
        values = {k: v for k, v in patch.model_dump().items() if v is not None}
        if "handle" in values:
            name = values["handle"].strip().lstrip("@")
            values["handle"] = f"@{name}" if name else ""
        if "anthropic_api_key" in values:
            values["anthropic_api_key"] = values["anthropic_api_key"].strip()
        settings.update(values)
        return settings.public()

    @app.post("/api/jobs/{jid}/cancel")
    def cancel(jid: str):
        return {"ok": studio.jobs.cancel(jid)}

    # Opening videos ---------------------------------------------------------------------------------------------

    @app.get("/api/nearby")
    def nearby():
        return [{k: v for k, v in item.items() if k != "path"} | {"ref": _ref(item["path"])}
                for item in desktop.nearby_videos()]

    def _ref(path: str) -> str:
        return hmac.new(key.encode(), path.encode(), hashlib.sha256).hexdigest()[:24]

    def _nearby_path(ref: str) -> Path:
        for item in desktop.nearby_videos():
            if hmac.compare_digest(_ref(item["path"]), ref):
                return Path(item["path"])
        raise HTTPException(404, "Bu video artık klasörde yok.")

    def _still(source: list[str], out: Path) -> Path:
        if not out.exists():
            out.parent.mkdir(parents=True, exist_ok=True)
            # Two pages may ask for the same picture at once, so each request writes its own temporary file.
            partial = out.with_name(f"{out.stem}.{secrets.token_hex(4)}.part.jpg")
            try:
                with thumbs_lock:
                    if out.exists():
                        return out
                    run([*source, "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "5", str(partial)])
                if not partial.exists():
                    raise HTTPException(404, "Kapak yok.")
                partial.replace(out)
            finally:
                partial.unlink(missing_ok=True)
        return out

    @app.get("/api/nearby/{ref}/thumb")
    def nearby_thumb(ref: str):
        path = _nearby_path(ref)
        stamp = f"{ref}-{int(path.stat().st_mtime)}"
        return FileResponse(_still(["-ss", "1", "-i", str(path)], settings.home / "kapaklar" / f"{stamp}.jpg"),
                            headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/nearby/{ref}/open")
    def nearby_open(ref: str):
        return public_project(studio.open_file(_nearby_path(ref)))

    @app.post("/api/pick")
    def pick(request: Request):
        local_only(request)
        path = desktop.pick_video()
        return public_project(studio.open_file(path)) if path else None

    @app.post("/api/projects")
    def open_project(body: NewProject, request: Request):
        if not re.match(r"^https?://", body.input.strip(), re.IGNORECASE):
            local_only(request)  # Only this computer may open files by path.
        return public_project(studio.open_input(body.input))

    @app.put("/api/upload")
    async def upload(request: Request, name: str = "video.mp4"):
        settings.projects_dir.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=settings.projects_dir, prefix="yukleme-", suffix=".tmp")
        path = Path(temp)
        try:
            with os.fdopen(fd, "wb") as fh:
                async for chunk in request.stream():
                    await run_in_threadpool(fh.write, chunk)
            return public_project(await run_in_threadpool(studio.adopt_upload, path, name))
        finally:
            path.unlink(missing_ok=True)

    # Projects ---------------------------------------------------------------------------------------------------

    @app.get("/api/projects")
    def projects():
        return [public_project(p, brief=True) for p in studio.store.list()]

    @app.get("/api/projects/{pid}")
    def project(pid: str):
        return public_project(studio.store.get(pid))

    @app.delete("/api/projects/{pid}")
    def delete_project(pid: str):
        studio.delete_project(pid)
        return {"ok": True}

    @app.get("/api/projects/{pid}/thumb")
    async def thumb(pid: str):
        source = studio.store.get(pid)["source"]
        out = studio.store.folder(pid) / "kapak.jpg"
        if source["thumbnail"] and not out.exists():
            with contextlib.suppress(httpx.HTTPError):
                reply = await studio.relay.client.get(source["thumbnail"])
                if reply.status_code == 200 and reply.headers.get("content-type", "").startswith("image/"):
                    out.write_bytes(reply.content)

        def from_video() -> Path:
            return _still(studio.preview(pid).inputs[0].args(source["duration"] * 0.1), out)

        return FileResponse(out if out.exists() else await run_in_threadpool(from_video), media_type="image/jpeg")

    @app.get("/api/projects/{pid}/play")
    def play(pid: str, fresh: bool = False):
        kind = studio.preview(pid, fresh=fresh).kind
        if kind == "file":
            return {"kind": "file", "url": f"/api/projects/{pid}/media"}
        return {"kind": "hls", "url": f"/api/projects/{pid}/hls/index.m3u8"}

    async def _relay(source, url: str, request: Request) -> Response:
        try:
            status, headers, upstream = await studio.relay.open(source, url, request.headers.get("range"))
        except UpstreamError as exc:
            raise HTTPException(502, str(exc)) from exc

        async def body():
            try:
                async for chunk in upstream.aiter_raw(1 << 16):
                    yield chunk
            finally:
                await upstream.aclose()

        return StreamingResponse(body(), status, headers)

    @app.get("/api/projects/{pid}/media")
    async def media(pid: str, request: Request):
        preview = await run_in_threadpool(studio.preview, pid)
        source = preview.inputs[0]
        if not source.remote:
            return FileResponse(source.url)
        return await _relay(source, source.url, request)

    @app.get("/api/projects/{pid}/hls/{name}")
    async def hls(pid: str, name: str, request: Request):
        preview = await run_in_threadpool(studio.preview, pid)
        kind = "application/vnd.apple.mpegurl"
        if preview.kind == "convert":
            if name == "index.m3u8":
                return Response(studio.converter.playlist(studio.store.get(pid)["source"]["duration"]), media_type=kind)
            found = re.fullmatch(r"(\d{1,6})\.ts", name)
            if not found:
                raise HTTPException(404)
            try:
                piece = await run_in_threadpool(studio.preview_segment, pid, int(found.group(1)))
            except UpstreamError as exc:
                raise HTTPException(exc.status, str(exc)) from exc
            return FileResponse(piece, media_type="video/mp2t")
        source = preview.inputs[0]
        try:
            if name == "index.m3u8":
                return Response(await studio.relay.playlist(pid, source, source.url), media_type=kind)
            token, _, ext = name.partition(".")
            url = studio.relay.lookup(pid, token)
            if not url:
                raise HTTPException(404, "Önizleme bağlantısı yenilenmeli.")
            if ext == "m3u8":
                return Response(await studio.relay.playlist(pid, source, url), media_type=kind)
        except UpstreamError as exc:
            raise HTTPException(502, str(exc)) from exc
        return await _relay(source, url, request)

    @app.get("/api/projects/{pid}/levels")
    def levels(pid: str, start: float = 0.0, end: float = 0.0):
        if end > start:
            return studio.levels_between(pid, start, min(end, start + 900))
        return studio.levels_payload(studio.source_levels(pid), SCAN)

    @app.get("/api/projects/{pid}/words")
    def source_words(pid: str):
        studio.store.get(pid)
        return studio.source_words(pid)

    @app.get("/api/projects/{pid}/prompt")
    def moments_question(pid: str):
        words = studio.source_words(pid)
        if not words:
            raise StudioError("Önce videonun konuşması gerekiyor.")
        return {"text": moments_prompt(studio.store.get(pid)["source"]["title"], words) + CHAT_SUFFIX}

    @app.post("/api/projects/{pid}/{action}")
    def analyse(pid: str, action: str):
        work = {"scan": studio.scan, "transcribe": studio.transcribe_source, "moments": studio.claude_moments}.get(action)
        if not work:
            raise HTTPException(404)
        return work(pid).public()

    # Clips ------------------------------------------------------------------------------------------------------

    @app.put("/api/projects/{pid}/clips")
    def new_clip(pid: str, body: NewClip):
        return public_clip(studio.create_clip(pid, body.start, body.end, body.title.strip()))

    base = "/api/projects/{pid}/clips/{cid}"

    @app.get(base)
    def clip(pid: str, cid: str):
        return public_clip(studio.store.clip(pid, cid))

    @app.patch(base)
    def patch_clip(pid: str, cid: str, body: ClipPatch):
        values: dict = {}
        if body.name is not None:
            values["name"] = body.name.strip() or "Klip"
        if body.edit is not None:
            values["edit"] = body.edit.as_dict()
        if body.words is not None:
            values["words"] = [w.model_dump(exclude_none=True) for w in body.words]
        if body.post is not None:
            values["post"] = body.post.model_dump()
        return public_clip(studio.update_clip(pid, cid, values))

    @app.delete(base)
    def delete_clip(pid: str, cid: str):
        studio.delete_clip(pid, cid)
        return {"ok": True}

    @app.get(base + "/media")
    def clip_media(pid: str, cid: str):
        path = studio.clip_media(pid, cid)
        if not path.exists():
            raise HTTPException(404, "Kesit henüz hazır değil.")
        return FileResponse(path, media_type="video/mp4")

    @app.get(base + "/thumb")
    def clip_thumb(pid: str, cid: str):
        found = studio.store.clip(pid, cid)
        if not found["media"]:
            raise HTTPException(404, "Kesit henüz hazır değil.")
        out = studio.store.clip_folder(pid, cid) / f"kapak-{found['media']['version']}.jpg"
        at = min(found["start"] - found["media"]["offset"] + 1, found["media"]["duration"] - 0.2)
        return FileResponse(_still(["-ss", f"{max(at, 0):.2f}", "-i", str(studio.clip_media(pid, cid))], out))

    @app.get(base + "/levels")
    def clip_levels(pid: str, cid: str):
        return studio.levels_payload(studio.clip_levels(pid, cid), PEAKS)

    @app.post(base + "/captions")
    def captions(pid: str, cid: str, body: CaptionPreview):
        found = studio.store.clip(pid, cid)
        if not found["media"]:
            raise HTTPException(409, "Kesit henüz hazır değil.")
        edit = body.edit.as_dict()
        try:
            timeline = clip_timeline(edit, found["media"]["fps_exact"])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        words = [w.model_dump(exclude_none=True) for w in body.words]
        lang = found["language"] or "tr"
        script, groups = build_script(edit, words, lang, timeline, preview=True)
        return {"ass": script, "groups": groups, "duration": timeline.duration,
                "flagged": [w["id"] for w in words if flagged(w, lang)]}

    @app.post(base + "/transcribe")
    def transcribe_clip(pid: str, cid: str, body: Speech | None = None):
        return studio.transcribe_clip(pid, cid, body.language if body else "").public()

    @app.post(base + "/{action}")
    def clip_action(pid: str, cid: str, action: str):
        if action == "silence":
            return {"cuts": studio.remove_silence(pid, cid)}
        if action == "post":
            return studio.write_post(pid, cid)
        work = {"prepare": studio.prepare_clip, "faces": studio.find_faces, "export": studio.export}.get(action)
        if not work:
            raise HTTPException(404)
        return work(pid, cid).public()

    # Finished videos --------------------------------------------------------------------------------------------

    export_url = base + "/exports/{eid}"

    @app.get(export_url + "/file")
    def export_file(pid: str, cid: str, eid: str, download: bool = False):
        path = studio.export_file(pid, cid, eid)
        disposition = "attachment" if download else "inline"
        return FileResponse(path, media_type="video/mp4", filename=path.name, content_disposition_type=disposition)

    @app.post(export_url + "/reveal")
    def reveal(pid: str, cid: str, eid: str, request: Request):
        local_only(request)
        desktop.reveal(studio.export_file(pid, cid, eid))
        return {"ok": True}

    def _phone_link(path: str) -> dict:
        address = phone.lan_address()
        if not address:
            raise StudioError("Bilgisayar bir ağa bağlı görünmüyor. Wi-Fi'ı açıp tekrar dene.")
        url = f"http://{address}:{port}{path}?anahtar={quote(key)}"
        return {"url": url, "qr": phone.qr_svg(url)}

    @app.get("/api/phone")
    def phone_app(request: Request):
        local_only(request)
        return _phone_link("/")

    @app.get(export_url + "/phone")
    def phone_clip(pid: str, cid: str, eid: str, request: Request):
        local_only(request)
        studio.export_file(pid, cid, eid)
        return _phone_link(f"/telefon/{pid}/{cid}/{eid}")

    @app.get("/telefon/{pid}/{cid}/{eid}")
    def phone_page(pid: str, cid: str, eid: str):
        found = studio.store.clip(pid, cid)
        studio.export_file(pid, cid, eid)
        post = found["post"]
        text = " ".join([post["caption"], *(f"#{t}" for t in post["hashtags"])]).strip()
        page = (WEB_DIR / "telefon.html").read_text("utf-8")
        file = f"/api/projects/{pid}/clips/{cid}/exports/{eid}/file"
        for mark, value in {"{{ad}}": found["name"], "{{dosya}}": file, "{{metin}}": text}.items():
            page = page.replace(mark, html.escape(value, quote=True))
        return HTMLResponse(page)

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def unknown(rest: str):
        raise HTTPException(404, "Böyle bir adres yok.")

    app.mount("/fonts/ui", StaticFiles(directory=WEB_DIR / "fonts"))
    app.mount("/fonts", StaticFiles(directory=FONTS_DIR))
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True))
    return app
