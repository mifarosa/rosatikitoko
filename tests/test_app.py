import threading
import time

import av
import pytest
from fastapi.testclient import TestClient

from rosa.media.ffmpeg import Cancelled

from .conftest import SPOKEN, finish


def open_file(client, path):
    reply = client.post("/api/projects", json={"input": str(path)})
    assert reply.status_code == 200, reply.text
    return reply.json()


def make_clip(client, pid, start=3, end=7):
    clip = client.put(f"/api/projects/{pid}/clips", json={"start": start, "end": end}).json()
    assert finish(client, "section").state == "done"
    assert finish(client, "transcribe").state == "done"
    assert finish(client, "faces").state == "done"
    return client.get(f"/api/projects/{pid}/clips/{clip['id']}").json()


def test_local_file_to_finished_clip(client, media):
    project = open_file(client, media / "video.mp4")
    pid = project["id"]
    assert "path" not in project["source"]
    assert client.get(f"/api/projects/{pid}/play").json()["kind"] == "file"
    part = client.get(f"/api/projects/{pid}/media", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100

    clip = make_clip(client, pid)
    assert clip["status"] == "ready" and len(clip["words"]) == len(SPOKEN)
    base = f"/api/projects/{pid}/clips/{clip['id']}"
    edit = clip["edit"]
    assert edit["in"] == pytest.approx(3) and edit["out"] == pytest.approx(7)

    edit["cuts"], edit["audio"]["censor"], edit["layout"]["mode"] = [[4, 5]], "bleep", "split"
    captions = client.post(f"{base}/captions", json={"edit": edit, "words": clip["words"]}).json()
    assert "[Events]" in captions["ass"] and captions["duration"] == pytest.approx(3)
    assert captions["flagged"] == [SPOKEN.index("amk")]
    assert "AMK" not in captions["ass"]
    assert client.patch(base, json={"edit": edit, "name": "İlk klip / deneme"}).status_code == 200

    client.post(f"{base}/export")
    job = finish(client, "export")
    assert job.state == "done", job.message
    export = client.get(base).json()["exports"][0]
    assert "file" not in export and "/" not in export["name"]
    assert export["current"] is True
    client.patch(base, json={"edit": {**edit, "speed": 1.5}})
    assert client.get(base).json()["exports"][0]["current"] is False
    assert client.get(f"{base}/thumb").headers["content-type"] == "image/jpeg"
    video = client.get(f"{base}/exports/{export['id']}/file")
    out = client.studio.export_file(pid, clip["id"], export["id"])
    assert video.content == out.read_bytes()
    with av.open(str(out)) as box:
        picture, sound = box.streams.video[0], box.streams.audio[0]
        assert (picture.codec_context.width, picture.codec_context.height) == (1080, 1920)
        assert picture.codec_context.name == "h264" and sound.codec_context.name == "aac"
        assert box.duration / 1e6 == pytest.approx(3, abs=0.06)


def test_link_is_played_and_cut_without_downloading_it(client, site):
    project = client.post("/api/projects", json={"input": f"{site}/vod/master.m3u8"}).json()
    pid = project["id"]
    assert project["source"]["duration"] == pytest.approx(12, abs=0.2)
    play = client.get(f"/api/projects/{pid}/play").json()
    assert play["kind"] == "hls"
    playlist = client.get(play["url"]).text
    assert "127.0.0.1" not in playlist
    segment = next(line for line in playlist.splitlines() if line and not line.startswith("#"))
    body = client.get(play["url"].rsplit("/", 1)[0] + "/" + segment)
    assert body.status_code == 200 and body.content[:1] == b"G"  # MPEG-TS sync byte
    clip = make_clip(client, pid, 2, 6)
    assert clip["status"] == "ready", clip["error"]
    assert clip["media"]["height"] == 360 and clip["media"]["duration"] == pytest.approx(12, abs=0.2)


def test_unplayable_file_is_converted_piece_by_piece(client, media):
    pid = open_file(client, media / "video.mkv")["id"]
    play = client.get(f"/api/projects/{pid}/play").json()
    assert play["kind"] == "hls"
    assert client.get(play["url"]).text.count("#EXTINF") == 3
    piece = client.get(f"/api/projects/{pid}/hls/1.ts")
    assert piece.status_code == 200 and piece.content[:1] == b"G"
    assert client.get(f"/api/projects/{pid}/hls/3.ts").status_code == 404
    assert client.get(f"/api/projects/{pid}/hls/..%2Fproje.json").status_code == 404


def test_recent_downloads_are_offered(client, media, monkeypatch, tmp_path):
    (tmp_path / "Downloads").mkdir()
    (tmp_path / "Downloads" / "yayın.mp4").write_bytes((media / "video.mp4").read_bytes())
    monkeypatch.setattr("rosa.share.desktop.Path.home", lambda: tmp_path)
    (found,) = client.get("/api/nearby").json()
    assert "path" not in found
    assert client.get(f"/api/nearby/{found['ref']}/thumb").content[:2] == b"\xff\xd8"
    project = client.post(f"/api/nearby/{found['ref']}/open").json()
    assert project["source"]["title"] == "yayın"
    assert client.get(f"/api/projects/{project['id']}/thumb").content[:2] == b"\xff\xd8"
    assert client.get("/api/nearby/uydurma/thumb").status_code == 404


def test_upload_from_phone(client, media):
    reply = client.put("/api/upload", params={"name": "../../Benim videom.mp4"}, content=(media / "video.mp4").read_bytes())
    assert reply.status_code == 200 and reply.json()["source"]["title"] == "Benim videom"
    assert client.put("/api/upload", params={"name": "x.mp4"}, content=b"bozuk").status_code == 400
    assert not list(client.studio.settings.projects_dir.glob("yukleme-*"))


def test_other_websites_cannot_use_the_app(client):
    assert client.get("/api/state", headers={"Host": "kotu.example"}).status_code == 403
    assert client.post("/api/projects", json={"input": "x"}, headers={"Origin": "https://kotu.example"}).status_code == 403
    assert client.get("/api/state", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get("/api/state").status_code == 200


def test_phone_needs_the_key(client, media):
    phone = TestClient(client.app, client=("192.168.1.50", 5000), follow_redirects=False)
    assert phone.get("/api/state").status_code == 401
    assert phone.get("/?anahtar=yanlis").status_code == 401
    key = client.studio.settings["lan_token"]
    assert phone.get(f"/?anahtar={key}").status_code == 303
    assert phone.get("/api/state").json()["local"] is False
    refused = phone.post("/api/projects", json={"input": str(media / "video.mp4")})
    assert refused.status_code == 403  # A phone must not open arbitrary files on the computer.


def test_secrets_stay_on_the_computer(client):
    client.patch("/api/settings", json={"anthropic_api_key": "sk-ant-gizli", "handle": "mifarosa"})
    text = client.get("/api/state").text
    assert "sk-ant-gizli" not in text and client.studio.settings["lan_token"] not in text
    assert '"has_anthropic_key":true' in text and '"handle":"@mifarosa"' in text


def test_bad_input_is_explained(client):
    reply = client.post("/api/projects", json={"input": "merhaba"})
    assert reply.status_code == 400 and "link" in reply.json()["detail"]
    assert client.get("/api/projects/000000000000").status_code == 404
    assert client.get("/api/projects/..%2F..").status_code == 404


def test_framing_follows_the_user_within_a_video(client, media, monkeypatch):
    cam = {"x": 0.7, "y": 0.6, "w": 0.25}
    monkeypatch.setattr("rosa.studio.faces.analyse", lambda *a, **k: {"path": [], "cam": cam, "coverage": 0.9})
    pid = open_file(client, media / "video.mp4")["id"]
    first = make_clip(client, pid)
    assert first["edit"]["layout"]["mode"] == "split" and first["edit"]["layout"]["split"]["cam"] == cam

    first["edit"]["layout"]["mode"] = "fit"
    client.patch(f"/api/projects/{pid}/clips/{first['id']}", json={"edit": first["edit"]})
    second = make_clip(client, pid, 1, 5)
    assert second["edit"]["layout"]["mode"] == "fit"  # Same video: keep what the user chose.

    other = open_file(client, media / "video.mkv")["id"]
    assert make_clip(client, other)["edit"]["layout"]["mode"] == "split"  # New video: look again.


def test_spoken_language_is_the_users_choice_or_the_sites_word(client, media, monkeypatch):
    asked, usual = [], client.studio.transcriber.run
    monkeypatch.setattr(client.studio.transcriber, "run",
                        lambda *a, languages, **k: asked.append(languages) or usual(*a, languages=languages, **k))
    pid = open_file(client, media / "video.mp4")["id"]
    first = make_clip(client, pid)
    client.studio.store.change(pid, lambda p: p["source"].update(language="en"))
    make_clip(client, pid, 2, 6)
    base = f"/api/projects/{pid}/clips/{first['id']}"
    assert client.post(f"{base}/transcribe", json={"language": "../de"}).status_code == 422
    assert client.post(f"{base}/transcribe", json={"language": "de"}).status_code == 200
    finish(client, "transcribe")
    make_clip(client, pid, 1, 5)
    assert asked == [["tr"], ["en", "tr"], ["de"], ["de"]]  # The choice holds for later clips of the same video.


def test_cancelling_work_that_still_waits_frees_the_clip(client, media, monkeypatch):
    gate, usual = threading.Event(), client.studio.transcriber.run

    def slow(*args, cancel, **options):
        while not gate.is_set():
            if cancel.wait(0.02):
                raise Cancelled()
        return usual(*args, cancel=cancel, **options)

    monkeypatch.setattr(client.studio.transcriber, "run", slow)
    pid = open_file(client, media / "video.mp4")["id"]
    for start in (1, 4):
        client.put(f"/api/projects/{pid}/clips", json={"start": start, "end": start + 3})
    end = time.time() + 30
    waiting = []
    while not waiting and time.time() < end:  # One clip is being transcribed, the other waits for its turn.
        jobs = [j for j in client.get("/api/state").json()["jobs"] if j["kind"] == "transcribe"]
        waiting = [j for j in jobs if j["state"] == "waiting"] if len(jobs) == 2 else []
        time.sleep(0.03)
    base = f"/api/projects/{pid}/clips/{waiting[0]['clip']}"
    assert client.get(base).json()["words_state"] == "running"
    assert client.post(f"/api/jobs/{waiting[0]['id']}/cancel").json()["ok"]
    assert client.get(base).json()["words_state"] == "failed"
    assert client.post(f"{base}/export").status_code == 200
    gate.set()
    assert finish(client, "transcribe") and finish(client, "export").state == "done"

    # Stopping a second run keeps the captions the clip already had.
    other = next(c for c in client.get(f"/api/projects/{pid}").json()["clips"] if c["words"])
    base = f"/api/projects/{pid}/clips/{other['id']}"
    gate.clear()
    job = client.post(f"{base}/transcribe").json()
    client.post(f"/api/jobs/{job['id']}/cancel")
    assert finish(client, "transcribe").state == "cancelled"
    after = client.get(base).json()
    assert after["words_state"] == "ready" and after["words"] == other["words"]


def test_deleting_a_clip_in_progress_is_not_an_error(client, media, monkeypatch):
    started = threading.Event()

    def slow(*args, cancel, **options):
        started.set()
        cancel.wait(30)
        raise Cancelled()

    monkeypatch.setattr("rosa.studio.section.extract", slow)
    pid = open_file(client, media / "video.mp4")["id"]
    clip = client.put(f"/api/projects/{pid}/clips", json={"start": 1, "end": 4}).json()
    assert started.wait(10)
    assert client.delete(f"/api/projects/{pid}/clips/{clip['id']}").status_code == 200
    assert finish(client, "section").state == "cancelled"
