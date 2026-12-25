"""Links whose streams misbehave the way real sites do."""

import base64
import functools
import json
import threading
import time

import av
import httpx
import numpy as np
import pytest

from rosa.media import audio
from rosa.media.ffmpeg import run
from rosa.media.section import StreamInput
from rosa.sources import hls, listen, ytdlp
from rosa.sources.stream import Relay, UpstreamError

from .conftest import finish


@pytest.fixture(scope="session")
def dropped(media):
    """The twelve second video as a broadcast that dropped after six seconds: its timestamps jump, the playlist goes on."""
    root = media / "kopuk"
    root.mkdir()
    beep = "sine=f=440:r=48000:d=12,volume='if(between(t,8.5,9),1,0.02)':eval=frame"
    picture = ["-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-sc_threshold", "0", "-c:a", "aac"]
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-TARGETDURATION:2", "#EXT-X-PLAYLIST-TYPE:VOD"]
    for part, shift in ((0, 0), (1, 20)):
        run(["-ss", str(part * 6), "-i", str(media / "video.mp4"), "-f", "lavfi", "-ss", str(part * 6), "-i", beep,
             "-t", "6", "-map", "0:v", "-map", "1:a", *picture, "-output_ts_offset", str(shift), "-hls_time", "2",
             "-hls_list_size", "0", "-hls_segment_filename", str(root / f"{part}-%d.ts"), str(root / f"{part}.m3u8")])
        own = (root / f"{part}.m3u8").read_text().splitlines()
        first = next(i for i, line in enumerate(own) if line.startswith("#EXTINF"))
        lines += ["#EXT-X-DISCONTINUITY"] * part + own[first:-1]
    (root / "yayin.m3u8").write_text("\n".join([*lines, "#EXT-X-ENDLIST", ""]))
    return "kopuk/yayin.m3u8"


def scan(client, pid):
    client.post(f"/api/projects/{pid}/scan")
    return finish(client, "scan", timeout=20)


def picture(path, at):
    """A small grey picture of the frame shown at a time."""
    with av.open(str(path)) as box:
        for frame in box.decode(video=0):
            if frame.time >= at - 0.01:
                return frame.reformat(160, 90, "gray").to_ndarray().astype(int)
    raise AssertionError(f"no frame at {at}")


@pytest.mark.parametrize("start,end,looks", [(8.5, 11, (8.6, 10.5)), (3, 11, (3.2, 5.5, 6.5, 10))])
def test_cut_shows_what_the_player_showed(media, dropped, site, tmp_path, start, end, looks):
    source = StreamInput(f"{site}/{dropped}", height=360, hls=True)
    seen = []
    with hls.nearby([source], start, end, tmp_path / "parca", on_progress=seen.append) as near:
        from fractions import Fraction

        from rosa.media.section import extract

        assert not near[0].remote and near[0].begins <= start
        extract(near, start, end, tmp_path / "kesit.mp4", fps=Fraction(30), max_height=360)
    assert seen[-1] == 1 and not (tmp_path / "parca").exists()
    with av.open(str(tmp_path / "kesit.mp4")) as box:
        assert box.duration / 1e6 == pytest.approx(end - start, abs=0.1)
    for t in looks:
        cut = picture(tmp_path / "kesit.mp4", t - start)
        right, off = (np.abs(cut - picture(media / "video.mp4", t + d)).mean() for d in (0, 0.4))
        assert right < 4 < off, (t, right, off)


def test_sound_of_a_dropped_broadcast_stays_on_the_players_clock(dropped, site, tmp_path):
    source = StreamInput(f"{site}/{dropped}", hls=True)
    curve = listen.loudness(source, 20, duration=12)
    assert len(curve) == 240 and not np.isnan(curve).any()
    loud = np.flatnonzero(curve > curve.max() / 2) / 20
    assert loud[0] == pytest.approx(8.5, abs=0.1) and loud[-1] == pytest.approx(9, abs=0.1)

    assert listen.record(source, tmp_path / "ses.m4a")
    from rosa.media.ffmpeg import read_pcm

    pcm = np.abs(read_pcm(tmp_path / "ses.m4a", rate=16000, channels=1)[:, 0])
    assert len(pcm) / 16000 == pytest.approx(12, abs=0.1)
    beep = np.flatnonzero(pcm > pcm.max() / 2) / 16000
    assert beep[0] == pytest.approx(8.5, abs=0.05) and beep[-1] == pytest.approx(9, abs=0.05)


def test_scanning_a_long_broadcast_stops_at_the_budget(dropped, site, monkeypatch):
    monkeypatch.setattr(listen, "WORKERS", 1)
    fetched = []
    real = hls.Reader.get
    monkeypatch.setattr(hls.Reader, "get", lambda self, part: fetched.append(part) or real(self, part))
    source = StreamInput(f"{site}/{dropped}", hls=True)
    curve = listen.loudness(source, 20, duration=12, budget=1)
    assert len(fetched) < 6 and np.isnan(curve).any() and not np.isnan(audio.bridge(curve)).any()
    listen.complete(source, 20, curve, 6.5, 9.5)
    assert not np.isnan(curve[130:190]).any() and np.isnan(curve).any()
    loud = np.flatnonzero(curve > np.nanmax(curve) / 2) / 20
    assert loud[0] == pytest.approx(8.5, abs=0.1) and loud[-1] == pytest.approx(9, abs=0.1)


def test_zooming_in_listens_to_what_the_scan_left_out(client, dropped, site, monkeypatch):
    monkeypatch.setattr(listen, "WORKERS", 1)
    monkeypatch.setattr(listen, "loudness", functools.partial(listen.loudness, budget=1))
    pid = client.post("/api/projects", json={"input": f"{site}/{dropped}"}).json()["id"]
    assert scan(client, pid).state == "done"
    levels = f"/api/projects/{pid}/levels"
    assert client.get(levels).json()["partial"] is True
    near = client.get(levels, params={"start": 7, "end": 10}).json()
    heights = np.frombuffer(base64.b64decode(near["data"]), np.uint8)
    loud = near["start"] + np.flatnonzero(heights > 128) / 20
    assert loud[0] == pytest.approx(8.5, abs=0.1) and loud[-1] == pytest.approx(9, abs=0.1)
    client.get(levels, params={"start": 0, "end": 12})
    assert client.get(levels).json()["partial"] is False


def test_playlists_of_every_kind():
    found = hls.pieces("\n".join([
        "#EXTM3U", "#EXT-X-MEDIA-SEQUENCE:7", '#EXT-X-MAP:URI="bas.mp4",BYTERANGE="700@0"',
        "#EXTINF:4.5,", "#EXT-X-BYTERANGE:1000@700", "hepsi.mp4", "#EXTINF:4,", "#EXT-X-BYTERANGE:500", "hepsi.mp4",
        "#EXT-X-DISCONTINUITY", '#EXT-X-KEY:METHOD=AES-128,URI="/anahtar?a=1,2",IV=0x0A', "#EXTINF:2,", "son.ts"]),
        "https://site.example/v/liste.m3u8?imza=1")
    assert [(p.start, p.length, p.number, p.jump) for p in found] == [(0, 4.5, 7, False), (4.5, 4, 8, False), (8.5, 2, 9, True)]
    assert found[0].header == hls.Part("https://site.example/v/bas.mp4", (0, 699))
    assert found[1].body == hls.Part("https://site.example/v/hepsi.mp4", (1700, 2199))
    assert found[1].key is None and found[2].key == (hls.Part("https://site.example/anahtar?a=1,2"), "0x0A")
    assert hls.pieces("<html>giriş yap</html>", "https://site.example/") == []
    assert hls.pieces("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nalt.m3u8", "https://site.example/") == []


def test_encrypted_stream_is_cut(media, site, tmp_path):
    root = media / "kilit"
    root.mkdir()
    (root / "gizli.key").write_bytes(bytes(range(16)))
    (root / "bilgi.txt").write_text(f"gizli.key\n{root / 'gizli.key'}\n")
    run(["-i", str(media / "video.mp4"), "-c", "copy", "-hls_time", "2", "-hls_list_size", "0",
         "-hls_key_info_file", str(root / "bilgi.txt"), str(root / "yayin.m3u8")])
    source = StreamInput(f"{site}/kilit/yayin.m3u8", hls=True)
    assert listen.loudness(source, 20, duration=12) is None  # ffmpeg scans these.
    near = hls.window(source, 5, 9, tmp_path / "parca")
    run([*near.args(7), "-frames:v", "1", str(tmp_path / "kare.png")])
    assert np.abs(picture(tmp_path / "kare.png", 0) - picture(media / "video.mp4", 7)).mean() < 6


@pytest.mark.parametrize("name,flags", [("m4s", []), ("tek", ["-hls_flags", "single_file"])])
def test_stream_of_mp4_pieces_is_opened_heard_and_cut(client, media, site, name, flags):
    root = media / name
    root.mkdir()
    run(["-i", str(media / "video.mp4"), "-c", "copy", "-hls_time", "2", "-hls_list_size", "0", *flags,
         "-hls_segment_type", "fmp4", "-hls_fmp4_init_filename", "bas.mp4", str(root / "yayin.m3u8")])
    assert "#EXT-X-MAP" in (root / "yayin.m3u8").read_text()
    source = StreamInput(f"{site}/{name}/yayin.m3u8", hls=True)
    heard, plain = (listen.loudness(s, 20, duration=12) for s in (source, StreamInput(f"{site}/vod/low.m3u8", hls=True)))
    assert len(heard) == 240 and np.abs(heard - plain).max() < 0.02
    project = client.post("/api/projects", json={"input": source.url}).json()
    assert project["source"]["height"] == 360 and project["source"]["duration"] == pytest.approx(12, abs=0.1)
    clip = client.put(f"/api/projects/{project['id']}/clips", json={"start": 9, "end": 11}).json()
    job = finish(client, "section")
    assert job.state == "done", job.message
    offset = client.get(f"/api/projects/{project['id']}/clips/{clip['id']}").json()["media"]["offset"]
    cut = picture(client.studio.clip_media(project["id"], clip["id"]), 10 - offset)
    far = {n: np.abs(cut - picture(media / "video.mp4", 10 + n / 30)).mean() for n in range(-5, 6)}
    assert abs(min(far, key=far.get)) <= 1, far  # The sound starts 21 ms before the picture, which can round to a frame.


def test_lost_connection_is_explained(client, site, monkeypatch):
    pid = client.post("/api/projects", json={"input": f"{site}/vod/master.m3u8"}).json()["id"]
    play = client.get(f"/api/projects/{pid}/play").json()["url"]

    def lost(*args, **kwargs):
        raise httpx.ConnectError("yok")

    monkeypatch.setattr(httpx.AsyncClient, "send", lost)
    monkeypatch.setattr(httpx.Client, "send", lost)
    reply = client.get(play)
    assert reply.status_code == 502 and "ulaşılamadı" in reply.json()["detail"]
    client.studio.store.change(pid, lambda p: p["source"].update(thumbnail=f"{site}/kapak.jpg"))
    assert client.get(f"/api/projects/{pid}/thumb").content[:2] == b"\xff\xd8"  # A frame of the video instead.

    # An unreachable source must not look like a video without good moments.
    job = scan(client, pid)
    assert job.state == "failed" and "ulaşılamadı" in job.message
    assert not client.get(f"/api/projects/{pid}").json().get("scanned")


def test_a_refused_address_is_asked_for_again(client, site, monkeypatch):
    pid = client.post("/api/projects", json={"input": f"{site}/vod/master.m3u8"}).json()["id"]
    asked = []
    fresh = client.studio.link_info(pid)

    def info(pid, *, fresh=False, usual=fresh):
        asked.append(fresh)
        old = {**usual, "formats": [{**f, "url": f"{site}/vod/eski.m3u8"} for f in usual["formats"]]}
        return usual if fresh else old

    monkeypatch.setattr(client.studio, "link_info", info)
    assert scan(client, pid).state == "done" and asked.count(True) == 1


@pytest.mark.parametrize("answer", [b"", b"<html>", b'{"events": []}', None])
def test_missing_captions_do_not_stop_the_scan(client, site, monkeypatch, answer):
    monkeypatch.setattr("rosa.sources.ytdlp.caption_track", lambda *a: {"url": "https://altyazi.example/x"})

    def get(url, **options):
        if answer is None:
            raise httpx.ReadTimeout("yavaş")
        return httpx.Response(200, content=answer)

    monkeypatch.setattr("rosa.studio.httpx.get", get)
    pid = client.post("/api/projects", json={"input": f"{site}/vod/master.m3u8"}).json()["id"]
    assert scan(client, pid).state == "done"
    assert client.get(f"/api/projects/{pid}").json()["scanned"]


@pytest.mark.parametrize("name,kind,height", [
    ("vod/low.m3u8", "hls", 360),  # The way Kick clips arrive.
    ("video.mp4", "file", 360),
    ("sessiz.mp4", "file", 1080),
    ("on-bit.mp4", "convert", 180),
])
def test_links_that_come_without_details_are_looked_into(client, media, site, name, kind, height):
    if not (media / name).exists():
        size, pixels = (("1920x1080", "yuv420p") if name == "sessiz.mp4" else ("320x180", "yuv420p10le"))
        run(["-f", "lavfi", "-i", f"testsrc2=s={size}:r=50:d=6", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", pixels,
             str(media / name)])
    project = client.post("/api/projects", json={"input": f"{site}/{name}"}).json()
    pid, source = project["id"], project["source"]
    assert source["height"] == height and source["duration"] > 5 and source["fps"] == (30 if height == 360 else 50)
    play = client.get(f"/api/projects/{pid}/play").json()
    assert play["kind"] == ("hls" if kind == "convert" else kind) and client.studio.preview(pid).kind == kind
    assert client.get(play["url"]).status_code == 200
    assert scan(client, pid).state == "done"
    clip = client.put(f"/api/projects/{pid}/clips", json={"start": 1, "end": 4}).json()
    job = finish(client, "section")
    assert job.state == "done", job.message
    assert client.get(f"/api/projects/{pid}/clips/{clip['id']}").json()["media"]["height"] == height


def test_the_stream_knows_its_length_better_than_the_site(dropped, site):
    info = {"url": f"{site}/{dropped}", "ext": "mp4", "protocol": "m3u8_native", "duration": 9}
    ytdlp._look_inside(info)
    assert info["duration"] == pytest.approx(12, abs=0.1) and info["height"] == 360


def test_a_video_that_became_longer_is_heard_again(client, site):
    link = {"input": f"{site}/video.mp4"}
    pid = client.post("/api/projects", json=link).json()["id"]
    assert scan(client, pid).state == "done"
    assert client.post("/api/projects", json=link).json()["scanned"]
    client.studio.store.change(pid, lambda p: p["source"].update(duration=8))
    again = client.post("/api/projects", json=link).json()
    assert again["id"] == pid and not again["scanned"] and again["source"]["duration"] == pytest.approx(12, abs=0.1)


def test_captions_do_not_wait_for_the_sound(client, site, monkeypatch):
    said = {"events": [{"tStartMs": 1000, "dDurationMs": 900, "segs": [{"utf8": "merhaba"}]}]}
    monkeypatch.setattr("rosa.sources.ytdlp.caption_track", lambda *a: {"url": "https://altyazi.example/x"})
    monkeypatch.setattr("rosa.studio.httpx.get", lambda url, **k: httpx.Response(200, content=json.dumps(said)))
    monkeypatch.setattr(listen, "loudness", lambda *a, **k: (_ for _ in ()).throw(UpstreamError(403)))
    pid = client.post("/api/projects", json={"input": f"{site}/vod/master.m3u8"}).json()["id"]
    assert scan(client, pid).state == "failed"
    project = client.get(f"/api/projects/{pid}").json()
    assert project["has_words"] and not project["scanned"]
    assert [w["w"] for w in client.get(f"/api/projects/{pid}/words").json()] == ["merhaba"]


def test_cancelling_a_download_is_quick(dropped, site, monkeypatch):
    from rosa.media.ffmpeg import Cancelled

    cancel = threading.Event()
    source = StreamInput(f"{site}/{dropped}", hls=True)
    monkeypatch.setattr(httpx.Client, "stream", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("yok")))
    threading.Timer(0.1, cancel.set).start()
    began = time.time()
    with pytest.raises(Cancelled):
        listen.loudness(source, 20, duration=12, cancel=cancel)
    assert time.time() - began < 1


def test_unreachable_site_has_its_own_message():
    import asyncio

    async def go():
        relay = Relay()
        try:
            with pytest.raises(UpstreamError) as caught:
                await relay.open(StreamInput("http://127.0.0.1:9"), "http://127.0.0.1:9/x", None)
            assert caught.value.status == 0
        finally:
            await relay.close()
    asyncio.run(go())


def test_video_sites_are_read_in_short_requests(media, tmp_path):
    """YouTube slows down long answers, so ffmpeg has to ask for a video in many short ones."""
    import http.server

    from rosa.media.ffmpeg import splits_requests

    if not splits_requests():
        pytest.skip("this ffmpeg cannot split requests")
    asked = []
    body = (media / "video.mp4").read_bytes()

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            first, _, last = self.headers.get("Range", "bytes=0-").removeprefix("bytes=").partition("-")
            first, last = int(first), min(int(last or len(body)), len(body) - 1)
            asked.append(last - first + 1)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {first}-{last}/{len(body)}")
            self.send_header("Content-Length", str(last - first + 1))
            self.end_headers()
            self.wfile.write(body[first: last + 1])

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        source = StreamInput(f"http://127.0.0.1:{server.server_port}/video.mp4", request_size=100_000)
        run([*source.args(2), "-t", "8", "-c", "copy", str(tmp_path / "kesit.mp4")])
    finally:
        server.shutdown()
    assert len(body) > 300_000 and len(asked) > 3 and max(asked) <= 100_000
    with av.open(str(tmp_path / "kesit.mp4")) as box:
        assert box.duration / 1e6 > 7.5
