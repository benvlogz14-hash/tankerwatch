"""On-device speech recognition for the Terminal assistant (no cloud, no key, no cost).

Engine: ``sherpa-onnx`` (optional package, imported lazily) running the Moonshine tiny English int8
model. The model is a one-off ~103 MB download from the sherpa-onnx GitHub releases, checked against a
pinned size and SHA-256 and unpacked into ``<app.data_dir>/voice/<model>/``. After that nothing here
touches the network.

* :func:`status` - is the package here, is the model here, how far along is the download
* :func:`start_download` / :func:`download_model` - fetch and unpack the model
* :func:`transcribe` - 16 kHz mono 16-bit PCM (or a WAV of the same) to text, in a worker thread

Audio only ever lives in memory: it is never written to disk or logged, and neither is the text.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import importlib.util
import io
import logging
import os
import shutil
import tarfile
import threading
import wave
from pathlib import Path
from typing import Any, Optional

import httpx

from .config import settings

log = logging.getLogger("tankerwatch.voice")

MODEL = "sherpa-onnx-moonshine-tiny-en-int8"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL}.tar.bz2"
ARCHIVE_BYTES = 107_600_538
ARCHIVE_SHA256 = "d5fe6ec4334fef36255b2a4010412cad4c007e33103fec62fb5d17cad88086f2"
# The only files taken out of the archive, with their exact sizes. Everything else in it is ignored.
FILES = {
    "preprocess.onnx": 6_800_738,
    "encode.int8.onnx": 18_249_187,
    "uncached_decode.int8.onnx": 53_216_096,
    "cached_decode.int8.onnx": 45_264_830,
    "tokens.txt": 436_688,
    "LICENSE": 1_071,
}

RATE = 16_000
MAX_SECONDS = 15
MAX_BYTES = RATE * 2 * MAX_SECONDS
MIN_SECONDS = 0.1        # shorter than any word
SILENCE_PEAK = 0.003     # below this there is no speech, and the model invents words for silence
RETRY_PADS = (0.0, 0.25, 0.1)  # one-word clips sometimes come back blank; a little more quiet around them fixes it

NOT_INSTALLED = "Voice needs the sherpa-onnx package. Run: pip install sherpa-onnx, then restart TankerWatch."
NOT_SET_UP = "Voice is not set up yet. It needs a one-time download of about 103 MB."


class VoiceUnavailable(RuntimeError):
    """Voice cannot run right now; the message is fit to show to the user."""


# state: idle | downloading | unpacking | error
_progress: dict[str, Any] = {"state": "idle", "downloaded": 0, "error": None}
_task: Optional[asyncio.Task] = None
_recognizer: Any = None
_lock = threading.Lock()  # one recogniser, one clip at a time


# ----------------------------------------------------------------------------- status

def voice_dir() -> Path:
    return Path(settings.get("app.data_dir")) / "voice"


def model_dir() -> Path:
    return voice_dir() / MODEL


def package_installed() -> bool:
    try:
        return importlib.util.find_spec("sherpa_onnx") is not None
    except (ImportError, ValueError):
        return False


def _complete(folder: Path) -> bool:
    try:
        return all((folder / name).stat().st_size == size for name, size in FILES.items())
    except OSError:
        return False


def model_present() -> bool:
    return _complete(model_dir())


def busy() -> bool:
    return _progress["state"] in ("downloading", "unpacking")


def status() -> dict[str, Any]:
    installed, model = package_installed(), model_present()
    state = _progress["state"] if not model else "ready" if installed else "idle"
    done = ARCHIVE_BYTES if model or state == "unpacking" else _progress["downloaded"]
    message = {"downloading": "Downloading the voice model.", "unpacking": "Unpacking the voice model.",
               "error": _progress["error"], "ready": "Voice is ready."}.get(state, NOT_SET_UP)
    return {"installed": installed, "model": model, "ready": installed and model, "state": state,
            "downloaded": done, "total": ARCHIVE_BYTES, "percent": int(100 * done / ARCHIVE_BYTES),
            "error": _progress["error"] if state == "error" else None,
            "message": message if installed else NOT_INSTALLED}


# ----------------------------------------------------------------------------- download

def _unpack(archive: Path) -> None:
    """Copy the expected files out of a verified archive, then move them into place in one step.

    Output names come from :data:`FILES`, never from the archive, so it cannot write anywhere else.
    """
    staging = voice_dir() / "unpacking"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        wanted = {f"{MODEL}/{name}": name for name in FILES}
        with tarfile.open(archive, "r|bz2") as tar:
            for member in tar:
                name = wanted.get(member.name)
                if name and member.isreg() and member.size == FILES[name]:
                    with tar.extractfile(member) as src, open(staging / name, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1 << 20)
        if not _complete(staging):
            raise VoiceUnavailable("The voice model download was incomplete. Please try again.")
        shutil.rmtree(model_dir(), ignore_errors=True)
        staging.replace(model_dir())
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        with contextlib.suppress(OSError):
            archive.unlink(missing_ok=True)


async def _fetch(client: httpx.AsyncClient, archive: Path) -> None:
    digest, done = hashlib.sha256(), 0
    async with client.stream("GET", MODEL_URL) as resp:
        resp.raise_for_status()
        with open(archive, "wb") as fh:
            async for chunk in resp.aiter_bytes(1 << 18):
                done += len(chunk)
                if done > ARCHIVE_BYTES:
                    break
                digest.update(chunk)
                fh.write(chunk)
                _progress["downloaded"] = done
    if done != ARCHIVE_BYTES or digest.hexdigest() != ARCHIVE_SHA256:
        raise VoiceUnavailable("The voice model download did not match what was expected, so it was thrown away. "
                               "Please try again.")


async def download_model(client: Optional[httpx.AsyncClient] = None) -> bool:
    """Fetch, verify and unpack the model. True when it is in place; failures land in :func:`status`."""
    if model_present():
        return True
    if busy():
        return False
    _progress.update(state="downloading", downloaded=0, error=None)
    archive = voice_dir() / "model.tar.bz2.part"
    own = client is None
    try:
        client = client or httpx.AsyncClient(headers={"User-Agent": "TankerWatch/0.1"}, follow_redirects=True,
                                             timeout=30.0)
        archive.parent.mkdir(parents=True, exist_ok=True)
        await _fetch(client, archive)
        _progress["state"] = "unpacking"
        await asyncio.to_thread(_unpack, archive)
        _progress["state"] = "idle"
        log.info("voice model ready in %s", model_dir())
        return True
    except asyncio.CancelledError:
        _progress["state"] = "idle"
        raise
    except Exception as exc:  # noqa: BLE001 - shown to the user through status()
        log.warning("voice model setup failed: %s: %s", type(exc).__name__, exc)
        _progress.update(state="error", error=_explain(exc))
        return False
    finally:
        with contextlib.suppress(OSError):  # Windows: still open if we were cancelled mid-unpack; _unpack removes it
            archive.unlink(missing_ok=True)
        if own and client is not None:
            await client.aclose()


def _explain(exc: Exception) -> str:
    if isinstance(exc, VoiceUnavailable):
        return str(exc)
    if isinstance(exc, httpx.HTTPStatusError):
        return f"The voice model could not be downloaded (the server answered {exc.response.status_code})."
    if isinstance(exc, httpx.HTTPError):
        return "The voice model could not be downloaded. Check the internet connection and try again."
    if isinstance(exc, OSError):
        return "The voice model could not be saved. Check there is about 250 MB of free disk space and try again."
    return "The voice model could not be set up. Please try again."


def start_download() -> dict[str, Any]:
    """Start :func:`download_model` in the background unless it is running or done. Needs a running loop."""
    global _task
    if not model_present() and not busy() and (_task is None or _task.done()):
        _task = asyncio.create_task(download_model(), name="voice-model-download")
        _progress.update(state="idle", downloaded=0, error=None)
        return {**status(), "state": "downloading", "message": "Downloading the voice model."}
    return status()


# ----------------------------------------------------------------------------- transcription

def decode_audio(data: bytes) -> Any:
    """PCM or WAV bytes to a float32 numpy array. ValueError if it is not 16 kHz mono 16-bit."""
    import numpy as np
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(data)) as w:
                if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (RATE, 1, 2):
                    raise ValueError("Audio must be 16 kHz, mono, 16-bit.")
                data = w.readframes(w.getnframes())
        except (wave.Error, EOFError) as exc:
            raise ValueError("That WAV file could not be read.") from exc
    if len(data) % 2:
        raise ValueError("Audio must be 16-bit samples.")
    if len(data) > MAX_BYTES:
        raise ValueError(f"Audio must be {MAX_SECONDS} seconds or shorter.")
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def _get_recognizer() -> Any:
    """Build the recogniser on first use and keep it. Call with the lock held."""
    global _recognizer
    if _recognizer is None:
        if not package_installed():
            raise VoiceUnavailable(NOT_INSTALLED)
        if not model_present():
            raise VoiceUnavailable(NOT_SET_UP)
        try:
            import sherpa_onnx  # type: ignore
            d = model_dir()
            _recognizer = sherpa_onnx.OfflineRecognizer.from_moonshine(
                preprocessor=str(d / "preprocess.onnx"), encoder=str(d / "encode.int8.onnx"),
                uncached_decoder=str(d / "uncached_decode.int8.onnx"),
                cached_decoder=str(d / "cached_decode.int8.onnx"), tokens=str(d / "tokens.txt"),
                num_threads=max(1, min(4, (os.cpu_count() or 2) // 2)))
        except Exception as exc:  # noqa: BLE001 - a broken native library must not take the app down
            log.warning("voice engine failed to start: %s: %s", type(exc).__name__, exc)
            raise VoiceUnavailable("The voice engine could not start on this computer.") from exc
    return _recognizer


def _transcribe(data: bytes) -> str:
    import numpy as np
    audio = decode_audio(data)
    with _lock:
        rec = _get_recognizer()
        if len(audio) < RATE * MIN_SECONDS or float(np.abs(audio).max()) < SILENCE_PEAK:
            return ""
        for pad in RETRY_PADS:
            stream = rec.create_stream()
            stream.accept_waveform(RATE, np.pad(audio, int(RATE * pad)))
            rec.decode_stream(stream)
            text = " ".join(stream.result.text.split())
            if text:
                return text
        return ""


async def transcribe(data: bytes) -> str:
    """Text spoken in ``data``, or '' for silence. Raises ValueError (bad audio) or VoiceUnavailable."""
    return await asyncio.to_thread(_transcribe, data)
