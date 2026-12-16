"""MAX voice profiles and a client for the isolated local Qwen3-TTS process."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import subprocess
import tempfile
import threading
from pathlib import Path
from time import monotonic

from jarvisai.agent.responder import fast_reply_phrases
from jarvisai.settings.paths import app_data_dir, resource_path
from jarvisai.voice.activation import WAKE_ACK_TEXT
from jarvisai.voice.neural import _play_wave, piper_python

MAX_VOICES = {
    "qwen:ru": ("Studio Russian", "ru"),
    "qwen:en": ("Studio British English", "en"),
    "qwen:butler-ru": ("Butler Russian", "ru"),
    "qwen:butler-en": ("Butler British English", "en"),
}
LEGACY_VOICES = ("qwen:ru", "qwen:en")
MODEL_REPO = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
MODEL_REVISION = "adb6d71dada2ab59e5f54add4140dd0605e8a5cf"
BASE_REPO = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
BASE_REVISION = "fd4b254389122332181a7c3db7f27e918eec64e3"
log = logging.getLogger(__name__)


def max_root() -> Path:
    return app_data_dir() / "tts" / "qwen"


def clip_path(root: Path, voice: str, text: str, rate: float = 1.0) -> Path:
    key = hashlib.sha256(text.encode("utf-8")).hexdigest()
    speed = "" if rate == 1.0 else f"-{rate:.4f}"
    return root / "clips" / f"{voice}-{key}{speed}.wav"


def read_max_options(root: Path) -> dict:
    try:
        options = json.loads((root / "ready.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return options if isinstance(options, dict) and options.get("device") in ("cpu", "cuda") else {}


def profile_dir(root: Path, options: dict) -> Path | None:
    name = options.get("profile")
    if isinstance(name, str) and len(name) == 12 and all(char in "0123456789abcdef" for char in name):
        return root / "profiles" / name
    return None


def model_available(path: Path) -> bool:
    return ((path / "model.safetensors").is_file()
            and (path / "speech_tokenizer" / "model.safetensors").is_file())


def installed_max_voices(root: Path) -> tuple[str, ...]:
    options = read_max_options(root)
    if (not options or not piper_python(root).is_file()
            or not (resource_path("scripts/qwen_voice_worker.py")).is_file()):
        return ()
    profile = profile_dir(root, options)
    if profile is None:
        return LEGACY_VOICES if "profile" not in options and model_available(root / "model") else ()
    if not model_available(root / "base-model"):
        return ()
    return tuple(token for token in MAX_VOICES
                 if (profile / f"{token.removeprefix('qwen:')}.wav").is_file()
                 and (profile / f"{token.removeprefix('qwen:')}.txt").is_file())


class MaxSynth:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._worker: subprocess.Popen | None = None
        self._events: queue.Queue[str | None] = queue.Queue()
        self._retry_after = 0.0
        self._profile: Path | None = None

    def _start(self, options: dict, profile: Path | None) -> None:
        self.close()
        self._profile = profile
        model = self.root / ("base-model" if profile else "model")
        args = ["--profile-dir", str(profile)] if profile else []
        worker = resource_path("scripts/qwen_voice_worker.py")
        env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        self._worker = subprocess.Popen(
            [str(piper_python(self.root)), "-X", "utf8", "-u", str(worker),
             str(model), "--device", options["device"], *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
            env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        process, events = self._worker, self._events

        def read_events() -> None:
            assert process.stdout is not None
            try:
                for line in process.stdout:
                    events.put(line)
            except (OSError, ValueError):
                log.debug("MAX voice worker output closed", exc_info=True)
            finally:
                events.put(None)

        threading.Thread(target=read_events, name="max-voice-output", daemon=True).start()

    def speak(self, token: str, text: str, rate: float, volume: float,
              output: str | None, stop: threading.Event) -> str:
        _, lang = MAX_VOICES[token]
        options = read_max_options(self.root)
        if not options:
            raise RuntimeError("MAX voices are not installed")
        profile = profile_dir(self.root, options)
        voice = token.removeprefix("qwen:")
        cacheable = text in fast_reply_phrases(lang)
        cached = clip_path(profile or self.root, voice if profile else lang, text, rate if cacheable else 1.0)
        if cached.is_file():
            log.info("MAX speech cache hit: voice=%s", voice)
            return _play_wave(cached, volume, output, stop)
        if text == WAKE_ACK_TEXT[lang]:
            raise RuntimeError("MAX wake clip is missing")
        if monotonic() < self._retry_after:
            raise RuntimeError("MAX voice is temporarily unavailable")
        # Only known fixed replies go on disk. Stage them on the same volume
        # so another process can never read a partially written WAV.
        if cacheable:
            try:
                cached.parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                cacheable = False
        started = monotonic()
        with tempfile.TemporaryDirectory(prefix="jarvis-max-voice-",
                                         dir=cached.parent if cacheable else None) as temp:
            wave_path = Path(temp) / "speech.wav"
            try:
                if self._worker is None or self._worker.poll() is not None or profile != self._profile:
                    self._start(options, profile)
                assert self._worker is not None and self._worker.stdin is not None
                request = {"voice": voice, "lang": lang, "text": text, "rate": rate, "path": str(wave_path)}
                self._worker.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
                self._worker.stdin.flush()
                deadline = monotonic() + 45.0
                while not stop.is_set() and monotonic() < deadline:
                    try:
                        line = self._events.get(timeout=0.08)
                    except queue.Empty:
                        continue
                    if line is None:
                        raise RuntimeError("MAX voice process closed")
                    response = json.loads(line)
                    if response.get("ok") is not True:
                        raise RuntimeError(response.get("error", "MAX voice failed"))
                    log.info("MAX speech synthesis: voice=%s elapsed_ms=%.0f", voice, (monotonic() - started) * 1000)
                    reason = _play_wave(wave_path, volume, output, stop)
                    if cacheable and reason == "completed":
                        try:
                            wave_path.replace(cached)
                        except OSError:
                            log.debug("Could not cache MAX confirmation", exc_info=True)
                    return reason
                if stop.is_set():
                    self.close()
                    return "interrupted"
                raise TimeoutError("MAX voice synthesis timed out")
            except (OSError, ValueError, RuntimeError):
                self.close()
                self._retry_after = monotonic() + 30.0
                raise

    def close(self) -> None:
        process, self._worker = self._worker, None
        self._events = queue.Queue()
        if process is None:
            return
        if process.poll() is None:
            process.kill()
        process.wait(timeout=2.0)
        if process.stdin is not None:
            process.stdin.close()
        if process.stdout is not None:
            process.stdout.close()
