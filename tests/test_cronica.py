import hashlib
import json
import re
import subprocess
import time

import pytest
from starlette.testclient import TestClient

from cronica import devices as dev
from cronica import ks, serve
from cronica.devices import SOURCES, Devices, Failed
from cronica.recorder import Recorder

V, CAPS = "io.modelcontextprotocol/protocolVersion", "io.modelcontextprotocol/clientCapabilities"
INFO = "io.modelcontextprotocol/clientInfo"


@pytest.fixture
def recorder(tmp_path):
    """Every source simulated: the tests capture nothing of who runs them."""
    r = Recorder(Devices(SOURCES), tmp_path / "captures")
    yield r
    r.close()


@pytest.fixture
def client(recorder):
    with TestClient(serve.app_of(serve.Service(recorder)), base_url="http://127.0.0.1:8791") as c:
        yield c


def ask(client, method, key=None, headers=None, **params):
    meta = {V: "2026-07-28", CAPS: {}, INFO: {"name": "test", "version": "1"}}
    if key:
        meta[serve.KEY] = key
    more = {"Mcp-Name": params.get("name") or params.get("uri")} if method != "tools/list" else {}
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": dict(params, _meta=meta)},
                    headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2026-07-28",
                             "Mcp-Method": method, **more, **(headers or {})})
    text = r.text
    if text.startswith(("event:", "data:")):
        text = next(line[5:] for line in text.splitlines() if line.startswith("data:") and len(line) > 6)
    return json.loads(text)


def probe(path):
    """(seconds, {the kinds of its streams}) of a media file."""
    said = subprocess.run([dev.ffmpeg_path(), "-hide_banner", "-i", str(path)], capture_output=True).stderr.decode()
    h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", said).groups()
    return int(h) * 3600 + int(m) * 60 + float(s), set(re.findall(r"Stream .*?: (Video|Audio): ", said))


def loudness(path):
    said = dev.ffmpeg("-i", path, "-af", "volumedetect", "-vn", "-f", "null", "-")[1]
    return float(re.search(r"max_volume: (-?[\d.]+)", said)[1])


# --- photos


@pytest.mark.parametrize("source, begins", [("screen", b"\x89PNG"), ("camera", b"\xff\xd8")])
def test_photo(recorder, source, begins):
    told, path, shown = recorder.photo(source)
    assert path.read_bytes().startswith(begins) and shown.startswith(b"\xff\xd8")
    assert told["simulated"] and told["file"] == str(path)
    assert list(recorder.folder.iterdir()) == [path]


def test_two_photos_are_two_files(recorder):
    assert recorder.photo()[1] != recorder.photo()[1]


# --- recordings


@pytest.mark.parametrize("video, sound, suffix, streams", [
    ("screen", "none", ".mp4", {"Video"}), ("screen", "both", ".mp4", {"Video", "Audio"}),
    ("camera", "microphone", ".mp4", {"Video", "Audio"}), ("none", "system", ".m4a", {"Audio"})])
def test_record_ends_by_itself(recorder, video, sound, suffix, streams):
    run = recorder.record(2, video, sound)
    assert run["state"] == "recording"
    done = recorder.view(run["recording"], 40)
    assert done["state"] == "completed" and "endedEarly" not in done
    path = recorder.path_of(run["recording"])
    seconds, kinds = probe(path)
    assert path.suffix == suffix and kinds == streams and 1.5 < seconds < 6
    assert list(recorder.folder.iterdir()) == [path]
    if "Audio" in streams:
        assert loudness(path) > -20


def test_stop_and_one_at_a_time(recorder):
    run = recorder.record(600)
    with pytest.raises(Failed) as e:
        recorder.record(5)
    assert e.value.cls == "transient" and run["recording"] in str(e.value)
    time.sleep(1)
    done = recorder.stop()
    assert done["state"] == "completed" and done["seconds"] < 20
    assert recorder.stop(run["recording"]) == done
    with pytest.raises(Failed):
        recorder.stop()


def test_a_source_that_dies_keeps_what_there_was(recorder, monkeypatch):
    pictures = []
    real = dev.Picture
    monkeypatch.setattr("cronica.recorder.Picture", lambda *a: pictures.append(real(*a)) or pictures[-1])
    run = recorder.record(600)
    time.sleep(3)
    pictures[0].process.stdin.write(b"q")
    pictures[0].process.stdin.flush()
    done = recorder.view(run["recording"], 30)
    assert done["state"] == "completed" and "picture ended" in done["endedEarly"]


def test_a_source_that_does_not_start_leaves_nothing(recorder, monkeypatch):
    monkeypatch.setattr(recorder.devices, "camera_input", lambda name: (["-f", "lavfi", "-i", "nosuch"], "broken"))
    with pytest.raises(Failed):
        recorder.record(5, "camera", "microphone")
    assert recorder.active is None and list(recorder.folder.iterdir()) == []
    assert recorder.record(1)["state"] == "recording"


def test_closing_saves_the_recording(recorder):
    run = recorder.record(600)
    recorder.close()
    assert recorder.view(run["recording"])["state"] == "completed"


def test_the_sound_is_put_at_its_time(recorder, tmp_path):
    class Part:
        pass
    picture, sound = Part(), Part()
    picture.path, sound.path = tmp_path / "p.mkv", tmp_path / "s.wav"
    dev.ffmpeg("-f", "lavfi", "-i", "testsrc=duration=4:rate=15", picture.path)
    dev.ffmpeg("-f", "lavfi", "-i", "sine=duration=2:sample_rate=48000", sound.path)
    picture.began, sound.began = 100.0, 101.5
    recorder._join(tmp_path / "out.mp4", picture, [sound])
    said = dev.ffmpeg("-i", tmp_path / "out.mp4", "-af", "silencedetect=n=-40dB:d=0.5", "-vn", "-f", "null", "-")[1]
    assert float(re.search(r"silence_end: ([\d.]+)", said)[1]) == pytest.approx(1.5, abs=0.06)


# --- the devices


def test_cameras_in_a_listing():
    listing = ('[in#0 @ 1] "Integrated Camera" (video)\n[in#0 @ 1]   Alternative name "@device_pnp_x"\n'
               '[in#0 @ 1] "OBS" (audio, video)\n[in#0 @ 1] "Microphone (Realtek)" (audio)\n')
    assert dev.cameras_in(listing) == ["Integrated Camera", "OBS"]


def test_best_size():
    line = "  pixel_format=yuyv422  min s={0} fps=5 max s={0} fps={1}\n"
    offered = [("640x480", 30), ("1280x720", 30), ("1280x960", "30.0003"), ("1920x1080", 5), ("3840x2160", 30)]
    assert dev.best_size("".join(line.format(*o) for o in offered)) == (1280, 960)
    assert dev.best_size("Could not run graph") is None


SHARED = '  pixel_format=bgr24  min s=640x360 fps=30 max s=640x360 fps=30\n'


def test_is_shared():
    from cronica.shared import is_shared
    own = "  pixel_format=yuyv422  min s=640x360 fps=5 max s=640x360 fps=30\n"
    assert is_shared(SHARED) and not is_shared(own) and not is_shared(own + SHARED) and not is_shared("in use")
    assert not is_shared("  vcodec=mjpeg  min s=640x360 fps=5 max s=640x360 fps=30\n" + SHARED)


@pytest.fixture
def shared_camera(tmp_path, monkeypatch):
    """(a recorder of a camera Windows shares, what became of the camera)."""
    from cronica import shared
    seen = []

    def pictures(index, width, height):
        seen.append(("opened", index, width, height))
        try:
            for i in range(1500):
                yield bytes([60 + i % 100]) * (width * height) + bytes([128]) * (width * height // 2)
                time.sleep(1 / 30)
        finally:
            seen.append("left")
    asked = lambda *a, **k: (1, SHARED) if "-list_options" in a else ffmpeg(*a, **k)  # noqa: E731
    ffmpeg = dev.ffmpeg
    monkeypatch.setattr(dev, "ffmpeg", asked)
    monkeypatch.setattr(shared, "pictures", pictures)
    r = Recorder(Devices(simulated=["microphone"]), tmp_path)
    monkeypatch.setattr(r.devices, "cameras", lambda: ["Other", "Cam"])
    yield r, seen
    r.close()


def test_a_photo_of_a_shared_camera(shared_camera):
    r, seen = shared_camera
    told, path, shown = r.photo("camera", camera="Cam")
    assert told["device"] == "Cam" and path.stat().st_size and shown[:2] == b"\xff\xd8"
    assert until(lambda: seen == [("opened", 1, 640, 360), "left"], 5)  # The camera is free again.


def test_a_recording_of_a_shared_camera_while_it_is_watched(shared_camera):
    r, seen = shared_camera
    live = r.live["camera"]
    live.watch()
    assert live.frames.after(0, 15)
    key = r.record(2, "camera", "microphone", camera="Cam")["recording"]
    told = r.view(key, 30)
    assert told["state"] == "completed" and told["seconds"] == pytest.approx(2, abs=0.7)
    assert live.frames.after(live.frames.count, 15)  # It goes on after the recording.
    live.unwatch()
    assert until(lambda: seen.count("left") == 3 == len(seen) - 3, 5)


def test_a_shared_camera_nobody_reads_is_not_opened(shared_camera, monkeypatch):
    from cronica import shared
    monkeypatch.setattr(shared, "OPENS_WITHIN", 0.2)
    r, seen = shared_camera
    r.devices.camera_input("Cam")
    time.sleep(0.6)
    assert not seen


SOCKET, WEBCAM, REMOTE = "Microfone (Realtek HD Audio Mic input)", "Microfone (HD Webcam C270)", "Remote Audio"


@pytest.mark.parametrize("listed, beneath, cameras, names, default, own", [
    ([], [SOCKET, WEBCAM], True, [WEBCAM, SOCKET], WEBCAM, [SOCKET, WEBCAM]),   # Remote Desktop
    ([REMOTE], [SOCKET, WEBCAM], True, [WEBCAM, REMOTE], WEBCAM, [WEBCAM]),     # and it shares a microphone
    ([SOCKET, WEBCAM], [SOCKET, WEBCAM], True, [WEBCAM, SOCKET], WEBCAM, []),   # at the computer itself
    ([REMOTE], [SOCKET], False, [REMOTE], None, []), ([], [], False, [], None, [])])
def test_a_cameras_microphone_is_always_the_default(monkeypatch, listed, beneath, cameras, names, default, own):
    monkeypatch.setattr(ks, "inputs", lambda: [(n, i, 48000, 1) for i, n in enumerate(beneath)])
    d = Devices()
    monkeypatch.setattr(d, "cameras", lambda: ["Logitech HD Webcam C270"] if cameras else [])
    assert d._microphones(listed) == (names, default, own)


def test_pick():
    there = ["Realtek Mic", "USB Mic"]
    assert dev.pick("microphone", None, there, "USB Mic") == "USB Mic" and dev.pick("microphone", None, there) == there[0]
    assert dev.pick("microphone", "usb", there) == "USB Mic"
    for name, among, cls in [("x", there, "underspecified"), (None, [], "capability")]:
        with pytest.raises(Failed) as e:
            dev.pick("microphone", name, among)
        assert e.value.cls == cls


# --- the server


def test_calls_over_http(client):
    assert {t["name"] for t in ask(client, "tools/list")["result"]["tools"]} == set(serve.TOOLS)
    s = ask(client, "tools/call", name="status", arguments={})["result"]["structuredContent"]
    assert s["cameras"] == ["Simulated camera"] and s["recording"] is None and len(s["simulated"]) == 4
    r = ask(client, "tools/call", name="photo", arguments={})["result"]
    assert r["content"][1]["type"] == "image"
    fetched(client, r["structuredContent"]["picture"])
    assert client.put("/mcp/artifacts/" + "0" * 64, content=b"x").status_code == 400
    assert client.get("/mcp/artifacts/" + "0" * 64).status_code == 404


def fetched(client, named):
    at = "/mcp/artifacts/" + named["artifact"][7:]
    got = client.get(at)
    assert "sha256:" + hashlib.sha256(got.content).hexdigest() == named["artifact"]
    assert len(got.content) == named["bytes"] and got.headers["content-type"] == named["mediaType"]
    assert client.head(at).status_code == 200


def test_a_recording_over_http(client):
    run = ask(client, "tools/call", name="record", arguments={"seconds": 1})["result"]["structuredContent"]
    r = ask(client, "tools/call", name="view", arguments={"recording": run["recording"], "wait": 40})["result"]
    assert r["structuredContent"]["media"]["mediaType"] == "video/mp4"
    fetched(client, r["structuredContent"]["media"])


def test_a_call_sent_again_captures_once(client, recorder):
    a = ask(client, "tools/call", key="k1", name="photo", arguments={})
    b = ask(client, "tools/call", key="k1", name="photo", arguments={})
    assert a["result"] == b["result"] and len(list(recorder.folder.iterdir())) == 1
    c = ask(client, "tools/call", key="k1", name="photo", arguments={"source": "camera"})
    assert c["result"]["isError"]


@pytest.mark.parametrize("name, arguments", [
    ("record", {}), ("record", {"seconds": 0}), ("record", {"seconds": 3601}), ("record", {"seconds": float("nan")}),
    ("record", {"seconds": "5"}), ("record", {"seconds": 5, "video": "none"}), ("record", {"seconds": 5, "sound": "x"}),
    ("record", {"seconds": 5, "camera": 1, "video": "camera"}), ("photo", {"source": "microphone"}),
    ("photo", {"display": 1.5}), ("photo", {"source": "camera", "camera": "other"}), ("view", {"recording": "x"}),
    ("stop", {}), ("status", {"x": 1})])
def test_what_is_refused_captures_nothing(recorder, name, arguments):
    r = serve.Service(recorder).call(name, arguments)
    assert r["isError"] and r["_meta"][serve.CLASS] == "underspecified"
    assert recorder.active is None and not (recorder.folder.exists() and list(recorder.folder.iterdir()))


def test_the_manifest_and_the_skill(client):
    uris = {r["uri"] for r in ask(client, "resources/list", name="x")["result"]["resources"]}
    assert uris == {"drome://tool.yaml", "skill://cronica/SKILL.md"}
    text = ask(client, "resources/read", uri="drome://tool.yaml")["result"]["contents"][0]["text"]
    assert set(re.findall(r"^    (\w+):", text, re.M)) == set(serve.TOOLS)


# --- the live view, through a real server: a browser holds its stream open, and closes it


class Url(str):
    def __new__(cls, at, talk):
        url = super().__new__(cls, at)
        url.talk = talk
        return url


@pytest.fixture
def served(recorder):
    import socket
    import threading
    import uvicorn
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    service = serve.Service(recorder, Hears())
    server = uvicorn.Server(uvicorn.Config(serve.app_of(service), host="127.0.0.1", port=port,
                                           log_level="warning", timeout_graceful_shutdown=1))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    assert until(lambda: server.started)
    yield Url(f"http://127.0.0.1:{port}", service.talk)
    server.should_exit = True
    t.join(5)


def until(true, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(0.02)
    return False


def some(chunks, n=3):
    got = b""
    for chunk in chunks:
        got += chunk
        if got.count(b"--frame") > n:
            return got
    raise AssertionError("the stream ended")


@pytest.mark.parametrize("source", ["camera", "screen"])
def test_the_live_view(served, recorder, source):
    import httpx
    assert f'src="video.mjpg?source={source}"' in httpx.get(f"{served}/video?source={source}").text
    live = recorder.live[source]
    assert not live.running()
    with httpx.stream("GET", f"{served}/video.mjpg?source={source}", timeout=20) as r:
        assert b"\xff\xd8" in some(r.iter_bytes()) and live.running()
    assert until(lambda: not live.running())  # Closing the page closes the camera.
    assert not recorder.folder.exists()


def test_captures_while_it_is_watched(served, recorder):
    import httpx
    live = recorder.live["camera"]
    with httpx.stream("GET", served + "/video.mjpg", timeout=20) as r:
        chunks = r.iter_bytes()
        some(chunks)
        assert recorder.photo("camera")[1].read_bytes().startswith(b"\xff\xd8")
        run = recorder.record(3, "camera")
        assert live._process is None  # One ffmpeg has the camera: the recording's.
        some(chunks)
        assert recorder.photo("camera")[0]["device"] == "Simulated camera"
        assert recorder.view(run["recording"], 40)["state"] == "completed"
        assert probe(recorder.path_of(run["recording"]))[1] == {"Video"}
        seen = live.frames.count
        assert live.frames.after(seen + 5, 15)  # It goes on after the recording.
    assert until(lambda: not live.running())


# --- listening and speaking


class Hears:
    """A speech model for the simulated microphone, whose tone it takes for words."""

    def load(self):
        pass

    def spans(self, sound):
        import numpy as np
        loud = np.flatnonzero(np.abs(sound) > 0.05)
        return [(loud[0] / 16000, loud[-1] / 16000)] if len(loud) else []

    def words(self, sound, language=None):
        return f"{len(sound) / 16000:.0f} seconds", language or "pt"


@pytest.fixture
def service(recorder):
    return serve.Service(recorder, Hears())


@pytest.fixture
def talk(service):
    return service.talk


def test_listening_is_started_and_stopped(service, talk, recorder):
    assert talk.messages(0, 5) == {"entries": [], "listening": False}  # Not listening, it does not wait.
    r = service.call("listen", {"language": "en"})["structuredContent"]
    assert r["microphone"] == "Simulated microphone" and r["after"] == 0 and "follow --port 8791 --after 0" in r["follow"]
    assert recorder.status()["listening"]
    assert until(lambda: talk.listener.state == "hearing")
    assert service.call("unlisten", {})["structuredContent"] == {"listening": False, "last": 1}
    said = talk.messages()
    assert said["entries"][0]["text"].endswith("seconds") and said["entries"][0]["language"] == "en"
    assert not said["listening"]
    assert talk.listen()["after"] == 1  # Started again, the numbers go on.
    assert not recorder.folder.exists()  # Nothing heard is kept, and no picture is taken.


def test_it_sends_at_each_pause_and_goes_on(talk, monkeypatch):
    import numpy as np

    class Says(dev.Tone):
        def record(self, numframes):
            silent = self.at % (4 * dev.RATE) > dev.RATE
            return super().record(numframes) * np.float32(0 if silent else 1)
    monkeypatch.setattr(dev, "Tone", Says)
    talk.listen()
    assert talk.messages(0, 20)["entries"][0]["seq"] == 1
    second = talk.messages(1, 20)
    assert second["entries"][0]["seq"] == 2 and second["listening"]


@pytest.mark.parametrize("ending, parts", [(".", 2), ("", 1)])
def test_a_pause_ends_a_sentence_but_not_half_of_one(talk, monkeypatch, ending, parts):
    """A second of sound, 1.3 of silence, a second of sound."""
    import numpy as np

    class Says(dev.Tone):
        def record(self, numframes):
            at = self.at / dev.RATE
            return super().record(numframes) * np.float32(1 if at < 1 or 2.3 <= at < 3.3 else 0)
    monkeypatch.setattr(dev, "Tone", Says)
    monkeypatch.setattr(talk.listener.speech, "words", lambda sound, language=None: (f"{len(sound) / 16000:.0f}{ending}", "en"))
    talk.listen()
    assert until(lambda: len(talk.entries) == parts, 9)
    time.sleep(1)
    said = [e["text"] for e in talk.entries]
    assert len(said) == parts and (parts == 2 or int(said[0]) >= 4)  # Both parts, and the silence, in one.


def test_a_voice_makes_no_long_pause():
    import numpy as np

    from cronica.speak import RATE, tighten

    def part(seconds, level):
        return np.full(round(RATE * seconds), level, "<i2")
    spoken = np.concatenate([part(.3, 0), part(1, 5000), part(.9, 0), part(1, 6000), part(.1, 0), part(1, 7000), part(.8, 0)])
    made = tighten(spoken)
    assert abs(len(made) / RATE - (3 + .3 + .1)) < .15  # The long pause is short, the short one as it was.
    for level in (5000, 6000, 7000):  # Nothing spoken is lost.
        assert (made == level).sum() == RATE
    assert not len(tighten(part(1, 0)))


def test_it_does_not_hear_itself(talk, monkeypatch):
    talk.listen()
    talk.listener.hush(True)
    assert until(lambda: talk.listener.state == "hushed")
    before = len(talk.entries)
    time.sleep(1)
    assert talk.listener.state == "hushed" and len(talk.entries) <= before + 1
    talk.listener.hush(False)
    assert until(lambda: talk.listener.state == "hearing")


def test_say(service, talk, monkeypatch):
    r = service.call("say", {"text": "Hello"})["structuredContent"]
    assert r == {"said": True, "language": "en", "simulated": True}
    talk._heard("olá", "pt")
    assert talk.say("Olá")["language"] == "pt"  # Answered in the language spoken.
    for wrong in ({}, {"text": " "}, {"text": "x" * 601}, {"text": 5}):
        assert service.call("say", wrong)["_meta"][serve.CLASS] == "underspecified"
    from cronica.speak import read_aloud
    with pytest.raises(Failed):
        read_aloud("x", "en'; Remove-Item")
    monkeypatch.setattr(talk.recorder.devices, "speaker", lambda: None)
    assert service.call("say", {"text": "x"})["_meta"][serve.CLASS] == "capability"


def test_a_recording_takes_the_microphone_and_gives_it_back(talk, recorder):
    talk.listen()
    run = recorder.record(1, "none", "microphone")
    assert until(lambda: talk.listener.state == "paused", 1)
    assert recorder.view(run["recording"], 30)["state"] == "completed"
    assert until(lambda: talk.listener.state == "hearing")


def test_it_ends_when_nobody_reads(talk, monkeypatch):
    monkeypatch.setattr("cronica.listen.UNREAD", 1)
    talk.listen()
    assert until(lambda: not talk.listener.on)
    assert "nobody read" in talk.messages(9)["problem"]


def test_a_listening_that_cannot_begin_says_why(talk, monkeypatch):
    def none(*_):
        raise Failed("capability", "no microphone")
    monkeypatch.setattr(talk.recorder.devices, "sound", none)
    with pytest.raises(Failed, match="no microphone"):
        talk.listen()


def test_an_answer_after_a_long_wait():
    from cronica.follow import answer_in
    body = '{"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": {"entries": []}}}'
    for text in (body, f"event: message\r\ndata: {body}\r\n\r\n",
                 f": ping - 2026-12-22 22:21:37\r\n\r\n: ping\r\n\r\nevent: message\r\ndata: {body}\r\n\r\n"):
        assert answer_in(text) == {"entries": []}


def test_follow(served, recorder):
    """One line for each thing said, as it comes, and one when it ends."""
    import threading
    from cronica.follow import follow
    talk = served.talk
    talk.listen()
    lines = []
    t = threading.Thread(target=follow, args=(int(served.rsplit(":", 1)[1]), 0, None, lines.append))
    t.start()
    talk._heard("olá", "pt")
    assert until(lambda: lines == ["Cronica (1): olá"])
    talk.unlisten()
    t.join(20)
    assert not t.is_alive() and lines[-1] == "Cronica: the listening ended"


def test_the_real_model_makes_out_a_sentence(tmp_path):
    """Read by Windows' own voice, as faint as a webcam hears it."""
    import wave
    import numpy as np
    from cronica.listen import Speech, to_16k
    speech, path = Speech(), tmp_path / "said.wav"
    try:
        speech.load()
    except Failed:
        pytest.skip("the speech model was not fetched")
    subprocess.run(["powershell", "-NoProfile", "-Command", "Add-Type -AssemblyName System.Speech; $s = New-Object "
                    f"System.Speech.Synthesis.SpeechSynthesizer; $s.SetOutputToWaveFile('{path}'); "
                    "$s.Speak('What am I holding in my hand?')"], check=True)
    with wave.open(str(path)) as w:
        rate, data = w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768
    sound = to_16k(np.concatenate([np.zeros(rate), data * 0.05, np.zeros(rate)])[:, None], rate)
    (began, *_), = [s for s in speech.spans(sound)][:1]
    assert 0.8 < began < 1.6
    text, language = speech.words(sound)
    assert "holding in my hand" in text.lower() and language == "en"
    assert speech.words(np.random.default_rng(0).normal(0, 0.002, 32000).astype("float32"))[0] == ""


def test_other_sites_cannot_watch(client, recorder):
    for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Host": "evil.example:8791"}):
        for path in ("/video", "/video.mjpg"):
            assert client.get(path, headers=headers).status_code == 403
    assert client.get("/video?source=x").status_code == 400
    assert not recorder.live["camera"].running()


def test_the_token(recorder):
    with TestClient(serve.app_of(serve.Service(recorder), token="t"), base_url="http://127.0.0.1:8791") as c:
        assert c.post("/mcp", json={}).status_code == c.get("/mcp/artifacts/" + "0" * 64).status_code == 401
        assert "result" in ask(c, "tools/list", headers={"Authorization": "Bearer t"})


def test_no_open_address_without_a_token(monkeypatch):
    monkeypatch.delenv("CRONICA_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        serve.main(["serve", "--http", "0.0.0.0:1"])
