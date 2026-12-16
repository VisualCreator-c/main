"""Keep the selected local Piper model loaded between utterances."""
from __future__ import annotations

import json
import logging
import queue
import subprocess
import tempfile
import threading
from pathlib import Path
from time import monotonic

from jarvisai.settings.paths import resource_path
from jarvisai.voice.neural import (SYNTHESIS_TIMEOUT, NeuralVoice, SpeechPlaybackError, _play_wave,
                                   model_path, piper_python, speak_neural)

log = logging.getLogger(__name__)


class PiperSession:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._voice: NeuralVoice | None = None
        self._process: subprocess.Popen | None = None
        self._events: queue.Queue[str | None] = queue.Queue()

    def prepare(self, voice: NeuralVoice) -> None:
        if voice == self._voice and self._process is not None and self._process.poll() is None:
            return
        self.close()
        worker = resource_path("scripts/piper_voice_worker.py")
        self._process = subprocess.Popen(
            [str(piper_python(self.root)), "-X", "utf8", "-u", str(worker), str(model_path(self.root, voice))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._voice = voice
        process, events = self._process, self._events

        def read_output() -> None:
            try:
                for line in process.stdout:
                    events.put(line)
            except (OSError, UnicodeError, ValueError):
                log.debug("Piper output closed", exc_info=True)
            finally:
                events.put(None)

        threading.Thread(target=read_output, name="piper-voice-output", daemon=True).start()

    def speak(self, voice: NeuralVoice, text: str, rate: float, volume: float, output: str | None,
              stop: threading.Event) -> str:
        if stop.is_set():
            return "interrupted"
        started = monotonic()
        with tempfile.TemporaryDirectory(prefix="jarvis-piper-") as directory:
            audio = Path(directory) / "speech.wav"
            try:
                self.prepare(voice)
                assert self._process is not None and self._process.stdin is not None
                request = {"text": text, "rate": rate, "path": str(audio)}
                self._process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
                self._process.stdin.flush()
                while not stop.is_set() and monotonic() - started < SYNTHESIS_TIMEOUT:
                    try:
                        line = self._events.get(timeout=0.06)
                    except queue.Empty:
                        continue
                    if line is None or json.loads(line).get("ok") is not True:
                        raise RuntimeError("Piper worker did not synthesize audio")
                    log.info("Piper ready for playback: voice=%s elapsed_ms=%.0f", voice.model_id,
                             (monotonic() - started) * 1000)
                    return _play_wave(audio, volume, output, stop)
                self.close()
                if stop.is_set():
                    return "interrupted"
                raise TimeoutError("Piper session timed out")
            except SpeechPlaybackError:
                raise
            except (OSError, ValueError, RuntimeError):
                self.close()
                if stop.is_set():
                    return "interrupted"
                if monotonic() - started >= SYNTHESIS_TIMEOUT:
                    raise
                log.warning("Piper session unavailable; trying the installed CLI", exc_info=True)
                return speak_neural(self.root, voice, text, rate, volume, output, stop)

    def close(self) -> None:
        process, self._process = self._process, None
        self._voice = None
        self._events = queue.Queue()
        if process is not None:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=2.0)
            process.stdin.close()
            process.stdout.close()
