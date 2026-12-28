"""Voice input tests: no network, no model and no sherpa-onnx package needed."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import wave
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("TW_APP__DATA_DIR", tempfile.mkdtemp(prefix="tw-voice-"))

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tankerwatch import voice  # noqa: E402
from tankerwatch.api_voice import router  # noqa: E402
from tankerwatch.config import settings  # noqa: E402

JS = Path(__file__).resolve().parent.parent / "web" / "voice-input.js"
NODE = shutil.which("node")
HDR = {"X-TankerWatch": "1"}
LOUD = b"\x00\x20\x00\xe0" * 8000  # 1 s square wave
CONTENT = {name: f"content of {name}".encode() for name in voice.FILES}


def make_archive(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


GOOD = {f"{voice.MODEL}/{n}": d for n, d in CONTENT.items()}


class FakeRecognizer:
    def __init__(self, *texts):
        self.texts, self.calls = list(texts), 0

    def create_stream(self):
        return SimpleNamespace(accept_waveform=lambda rate, x: None, result=SimpleNamespace(text=""))

    def decode_stream(self, stream):
        self.calls += 1
        stream.result.text = self.texts.pop(0) if self.texts else ""


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setitem(settings.data["app"], "data_dir", str(tmp_path))
    monkeypatch.setattr(voice, "FILES", {n: len(d) for n, d in CONTENT.items()})
    monkeypatch.setattr(voice, "_progress", {"state": "idle", "downloaded": 0, "error": None})
    monkeypatch.setattr(voice, "_task", None)
    monkeypatch.setattr(voice, "_recognizer", None)
    monkeypatch.setattr(voice, "package_installed", lambda: True)


@pytest.fixture
def serve(monkeypatch):
    """Pin the size and hash to ``archive`` and return a client factory that serves ``body``."""
    def _serve(archive: bytes, body: bytes | None = None, code: int = 200) -> httpx.AsyncClient:
        monkeypatch.setattr(voice, "ARCHIVE_BYTES", len(archive))
        monkeypatch.setattr(voice, "ARCHIVE_SHA256", hashlib.sha256(archive).hexdigest())
        return httpx.AsyncClient(transport=httpx.MockTransport(
            lambda req: httpx.Response(code, content=archive if body is None else body)))
    return _serve


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as c:
        yield c


def install_model():
    voice.model_dir().mkdir(parents=True)
    for name, data in CONTENT.items():
        (voice.model_dir() / name).write_bytes(data)


# ------------------------------------------------------------------ download
def test_download_unpacks_only_expected_files(serve, tmp_path):
    http = serve(make_archive({**GOOD, "../../evil.txt": b"x", "/abs.txt": b"x", f"{voice.MODEL}/../up.txt": b"x",
                               f"{voice.MODEL}/test_wavs/0.wav": b"x"}))
    assert voice.status()["ready"] is False
    assert asyncio.run(voice.download_model(http)) is True
    st = voice.status()
    assert st["ready"] and st["state"] == "ready" and st["percent"] == 100
    files = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file())
    assert files == sorted(f"voice/{voice.MODEL}/{n}" for n in CONTENT)  # archive and staging are gone too


def test_download_rejects_tampered_short_and_long(serve, tmp_path):
    archive = make_archive(GOOD)
    for body in (archive[:-1] + bytes([archive[-1] ^ 1]), archive[:-10], archive + b"more"):
        assert asyncio.run(voice.download_model(serve(archive, body))) is False
        st = voice.status()
        assert st["state"] == "error" and "did not match" in st["error"] and not st["ready"]
        assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_download_missing_file_link_or_http_error(serve):
    short = dict(GOOD)
    short.pop(f"{voice.MODEL}/tokens.txt")
    assert asyncio.run(voice.download_model(serve(make_archive(short)))) is False
    assert "incomplete" in voice.status()["error"]
    assert asyncio.run(voice.download_model(serve(b"x", b"", 404))) is False
    assert "404" in voice.status()["error"]
    assert asyncio.run(voice.download_model(serve(make_archive(GOOD)))) is True  # and a retry recovers


def test_setup_route_starts_once(client, monkeypatch):
    started = []

    async def fake_download():
        started.append(1)
        voice._progress["state"] = "downloading"
        await asyncio.sleep(30)

    monkeypatch.setattr(voice, "download_model", fake_download)
    assert client.post("/api/voice/setup").status_code == 403
    for _ in range(3):
        r = client.post("/api/voice/setup", headers=HDR)
        assert r.status_code == 200 and r.json()["state"] == "downloading"
    assert started == [1]


# ------------------------------------------------------------------ transcription
def test_decode_audio():
    assert voice.decode_audio(b"\x00\x40\x00\xc0").tolist() == [0.5, -0.5]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000)
        w.writeframes(LOUD)
    for bad in (b"abc", bytes(voice.MAX_BYTES + 2), buf.getvalue(), b"RIFF0000WAVEjunk"):
        with pytest.raises(ValueError):
            voice.decode_audio(bad)


def test_transcribe_skips_silence_and_retries_blanks(monkeypatch):
    rec = FakeRecognizer("", "  open the\nmap ")
    monkeypatch.setattr(voice, "_recognizer", rec)
    assert asyncio.run(voice.transcribe(bytes(32000))) == "" and rec.calls == 0
    assert asyncio.run(voice.transcribe(b"")) == "" and rec.calls == 0
    assert asyncio.run(voice.transcribe(LOUD)) == "open the map" and rec.calls == 2


def test_recognizer_built_once(monkeypatch):
    install_model()
    built = []

    def from_moonshine(**kw):
        built.append(kw)
        return FakeRecognizer("one", "two")
    monkeypatch.setitem(sys.modules, "sherpa_onnx",
                        SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_moonshine=from_moonshine)))

    async def both():
        return await asyncio.gather(voice.transcribe(LOUD), voice.transcribe(LOUD))
    assert sorted(asyncio.run(both())) == ["one", "two"]
    assert len(built) == 1 and built[0]["tokens"].endswith("tokens.txt")


# ------------------------------------------------------------------ routes
def test_routes_guard_and_errors(client, monkeypatch):
    assert client.get("/api/voice/status").json()["ready"] is False
    assert client.post("/api/voice", content=LOUD).status_code == 403
    r = client.post("/api/voice", content=LOUD, headers=HDR)
    assert r.status_code == 409 and "not set up" in r.json()["detail"]
    assert client.post("/api/voice", content=bytes(voice.MAX_BYTES + 2), headers=HDR).status_code == 413
    install_model()
    monkeypatch.setattr(voice, "_recognizer", FakeRecognizer("show me the news"))
    assert client.post("/api/voice", content=LOUD, headers=HDR).json() == {"text": "show me the news"}
    assert client.post("/api/voice", content=b"abc", headers=HDR).status_code == 400


def test_routes_without_package(client, monkeypatch):
    monkeypatch.setattr(voice, "package_installed", lambda: False)
    st = client.get("/api/voice/status").json()
    assert st["installed"] is False and "pip install sherpa-onnx" in st["message"]
    for path in ("/api/voice/setup", "/api/voice"):
        assert client.post(path, headers=HDR).status_code == 409


# ------------------------------------------------------------------ browser side
def test_js_text_has_no_long_dashes():
    assert not re.search("[\u2013\u2014]", JS.read_text(encoding="utf-8"))


HARNESS = r"""
const fs = require('fs'); global.window = global;
const flush = () => new Promise(r => setImmediate(r));
let stopped = 0, closed = 0, proc, posted = null, micError = null, late = null;
const track = { stop() { stopped++; } };
const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
Object.defineProperty(global, 'navigator', { value: { mediaDevices: { getUserMedia: () => micError ? Promise.reject(micError)
  : late ? new Promise(r => { late = () => r(stream); }) : Promise.resolve(stream) } } });
global.AudioContext = class {        // no audioWorklet: exercises the ScriptProcessor fallback
  constructor() { this.sampleRate = 16000; this.state = 'running'; this.destination = {}; }
  createMediaStreamSource() { return { connect() {} }; }
  createScriptProcessor() { return proc = { connect() {}, disconnect() {} }; }
  close() { closed++; return Promise.resolve(); }
};
global.fetch = async (url, o) => { posted = o; return { ok: true, json: async () => ({ text: 'open the map' }) }; };
eval(fs.readFileSync(process.argv[1], 'utf8'));
const say = (seconds, amp) => { for (let i = 0; i < seconds * 16000 / 2048; i++)
  if (proc.onaudioprocess) proc.onaudioprocess({ inputBuffer: { getChannelData: () => new Float32Array(2048).fill(amp) } }); };
(async () => {
  const out = {}, states = [];
  let p = TWVoiceInput.listen({ onState: s => states.push(s) });
  const second = await TWVoiceInput.listen().catch(e => e.message);
  await flush(); say(1, 0.001); say(1, 0.2); say(2, 0.001);
  Object.assign(out, { text: await p, states, second, seconds: posted.body.byteLength / 32000, header: posted.headers['X-TankerWatch'] });
  posted = null; p = TWVoiceInput.listen(); await flush(); say(9, 0.02); out.steadyNoise = await p; out.sent = posted !== null;
  p = TWVoiceInput.listen(); await flush();
  for (let i = 0; i < 40; i++) { say(0.5, 0.2); say(0.1, 0.001); }
  await p; out.longest = posted.body.byteLength / 32000;
  const ac = new AbortController(); p = TWVoiceInput.listen({ signal: ac.signal }).catch(e => e.name); await flush(); ac.abort();
  out.abort = await p; out.stopped = stopped; out.closed = closed;
  late = true; stopped = 0; const ac2 = new AbortController();
  p = TWVoiceInput.listen({ signal: ac2.signal }).catch(e => e.name); await flush(); ac2.abort(); out.abortEarly = await p;
  late(); await flush(); out.lateStopped = stopped; late = null;
  p = TWVoiceInput.listen({ onLevel() { throw new Error('ui bug'); } }).catch(e => e.message); await flush(); stopped = 0; say(1, 0.2);
  out.uiBug = await p; out.uiBugStopped = stopped > 0;
  for (const name of ['NotAllowedError', 'NotFoundError']) {
    micError = Object.assign(new Error('raw'), { name }); out[name] = await TWVoiceInput.listen().catch(e => e.message); }
  console.log(JSON.stringify(out)); process.exit(0);
})();
"""


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_js_listen_with_stub_microphone():
    run = subprocess.run([NODE, "-e", HARNESS, str(JS)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0 and run.stdout, run.stderr
    out = json.loads(run.stdout)
    assert out["text"] == "open the map" and out["header"] == "1"
    assert out["states"] == ["starting", "listening", "hearing", "thinking", "idle"]
    assert out["second"] == "Already listening."
    assert 1.3 <= out["seconds"] <= 2.0                             # speech plus a little quiet, not the whole take
    assert out["steadyNoise"] == "" and out["sent"] is False        # a loud fan is not speech
    assert 13 <= out["longest"] <= 15
    assert out["abort"] == out["abortEarly"] == "AbortError"
    assert out["stopped"] >= 4 and out["closed"] == 4 and out["lateStopped"] >= 1
    assert out["uiBug"] == "ui bug" and out["uiBugStopped"]
    assert "blocked" in out["NotAllowedError"] and "No microphone" in out["NotFoundError"]
