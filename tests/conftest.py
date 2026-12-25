import functools
import http.server
import re
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rosa.config import Settings
from rosa.media.ffmpeg import run
from rosa.server import create_app

SPOKEN = "Abi şimdi bak işte tam burada oldu amk gerçekten inanılmaz bir şey".split()


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    """A small MP4, an MKV that browsers cannot play and an HLS copy of the same twelve seconds."""
    root = tmp_path_factory.mktemp("media")
    source = ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=12", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=12"]
    codec = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "60", "-c:a", "aac"]
    run([*source, *codec, "-movflags", "+faststart", str(root / "video.mp4")])
    run(["-i", str(root / "video.mp4"), "-c", "copy", str(root / "video.mkv")])
    (root / "vod").mkdir()
    run(["-i", str(root / "video.mp4"), "-c", "copy", "-hls_time", "2", "-hls_list_size", "0", "-hls_playlist_type", "vod",
         str(root / "vod" / "low.m3u8")])
    (root / "vod" / "master.m3u8").write_text(
        "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360,CODECS=\"avc1.64001e,mp4a.40.2\",FRAME-RATE=30\n"
        "low.m3u8\n")
    return root


@pytest.fixture(scope="session")
def site(media):
    """A stand-in for a streaming site on localhost."""

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            try:
                body = Path(self.translate_path(self.path)).read_bytes()
            except OSError:
                self.send_error(404)
                return
            span = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
            first, last = (int(span[1]), min(int(span[2] or len(body)), len(body) - 1)) if span else (0, len(body) - 1)
            self.send_response(206 if span else 200)
            if span:
                self.send_header("Content-Range", f"bytes {first}-{last}/{len(body)}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", self.guess_type(self.path))
            self.send_header("Content-Length", str(last - first + 1))
            self.end_headers()
            self.wfile.write(body[first: last + 1])

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(media)))
    server.handle_error = lambda *args: None  # ffmpeg hangs up as soon as it has what it needs.
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    app = create_app(Settings(tmp_path / "ev"))
    studio = app.state.studio

    def fake_run(source, *, model, languages, duration, on_progress, cancel):
        words = [{"id": i, "s": round(0.3 + i * 0.4, 2), "e": round(0.6 + i * 0.4, 2), "w": w} for i, w in enumerate(SPOKEN)]
        return {"language": "tr", "words": words}

    monkeypatch.setattr(studio.transcriber, "run", fake_run)
    with TestClient(app) as http_client:
        http_client.studio = studio
        yield http_client


def finish(client, kind, timeout=60):
    """Wait for every job of a kind and return the last one."""
    import time

    end = time.time() + timeout
    while time.time() < end:
        jobs = [j for j in client.studio.jobs._jobs.values() if j.kind == kind]
        if jobs and all(j.state in ("done", "failed", "cancelled") for j in jobs):
            return jobs[-1]
        time.sleep(0.03)
    raise TimeoutError(kind)
