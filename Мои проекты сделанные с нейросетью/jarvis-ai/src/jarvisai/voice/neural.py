"""Optional offline Piper CLI voices. The separately installed engine receives text on stdin."""
from __future__ import annotations

import logging
import re
import subprocess
import sys
import tempfile
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from jarvisai import build_flags
from jarvisai.settings.paths import app_data_dir
from jarvisai.voice.audio_in import list_devices, resolve_device


@dataclass(frozen=True)
class NeuralVoice:
    name: str
    lang: str
    model_id: str
    source_path: str
    revision: str
    sha256: str

    @property
    def token(self) -> str:
        return "piper:" + self.model_id


NEURAL_VOICES = (
    NeuralVoice("Ирина (нейро)", "ru", "ru_RU-irina-medium",
                "ru/ru_RU/irina/medium", "v1.0.0",
                "8ff38212d23da300bbe3705c645e6e5b9475f0bfde01558eb17813e22acaaaaa"),
    NeuralVoice("British Neural", "en", "en_GB-northern_english_male-medium",
                "en/en_GB/northern_english_male/medium", "e5349433ed883a32f893a434dc43a6c66b95ef7c",
                "41199d55776c142c151e018cf77bea80ca5f01b7b834f81cd781df5b751bf2fb"),
    NeuralVoice("Alba Neural", "en", "en_GB-alba-medium",
                "en/en_GB/alba/medium", "v1.0.0",
                "401369c4a81d09fdd86c32c5c864440811dbdcc66466cde2d64f7133a66ad03b"),
    NeuralVoice("Cori Neural", "en", "en_GB-cori-high",
                "en/en_GB/cori/high", "v1.0.0",
                "470b4dd634c98f8a4850d7626ffc3dfc90774628eeef6605a6dd8f88f30a5903"),
    NeuralVoice("LJ Speech Neural", "en", "en_US-ljspeech-high",
                "en/en_US/ljspeech/high", "bae641dcb5a608cff81ccaf7ff018baaca1a33e1",
                "5d4f08ba6a2a48c44592eed3ce56bf85e9de3dd4e20df90541ae68a8310c029a"),
) + ((
    # The publisher lists the Ruslan corpus under CC BY-NC-SA 4.0.
    NeuralVoice("Руслан (тестовый)", "ru", "ru_RU-ruslan-medium",
                "ru/ru_RU/ruslan/medium", "2f8dbe0bb0dde986411632bf014a13cdbe6596e7",
                "72a5f88e0b20928064eb45d88e1daa21f8af62d18613580d32cbb4aed48dcf7f"),
) if build_flags.BUILD_CHANNEL == "development" else ())
NEURAL_BY_TOKEN = {voice.token: voice for voice in NEURAL_VOICES}
PIPER_VERSION = "1.6.1"
SYNTHESIS_TIMEOUT = 15.0
log = logging.getLogger(__name__)


class SpeechPlaybackError(RuntimeError):
    """Output may already have been heard, so the utterance must not be retried."""


def neural_root() -> Path:
    return app_data_dir() / "tts" / "piper"


def piper_python(root: Path) -> Path:
    return root / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def model_path(root: Path, voice: NeuralVoice) -> Path:
    return root / "voices" / f"{voice.model_id}.onnx"


def installed_voices(root: Path) -> list[NeuralVoice]:
    if not piper_python(root).is_file() or not (root / f"piper-{PIPER_VERSION}.ready").is_file():
        return []
    return [voice for voice in NEURAL_VOICES
            if model_path(root, voice).is_file()
            and model_path(root, voice).with_suffix(".onnx.json").is_file()]


def natural_speech_text(text: str, lang: str) -> str:
    # Normalize common Markdown and symbols for the spoken version of a reply.
    text = re.sub(r"\[([^\]\n]+)\]\(https?://[^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#]+", "", text)
    text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+", " ", text)
    units = (
        {"ГБ": ("гигабайт", "гигабайта", "гигабайт"), "МБ": ("мегабайт", "мегабайта", "мегабайт"),
         "Гц": ("герц", "герца", "герц"), "%": ("процент", "процента", "процентов")}
        if lang == "ru" else
        {"GB": ("gigabyte", "gigabytes", "gigabytes"), "MB": ("megabyte", "megabytes", "megabytes"),
         "Hz": ("hertz", "hertz", "hertz"), "%": ("percent", "percent", "percent")}
    )

    def expand_unit(match: re.Match[str]) -> str:
        number, unit = match.groups()
        fraction = "." in number or "," in number
        if lang == "ru" and not fraction:
            value = int(number)
            index = 2 if 11 <= value % 100 <= 14 else (0 if value % 10 == 1 else 1 if 2 <= value % 10 <= 4 else 2)
        elif lang == "en" and not fraction:
            index = 0 if int(number) == 1 else 2
        else:
            index = 1
        return f"{number} {units[unit][index]}"

    unit_pattern = "|".join(re.escape(unit) for unit in units)
    text = re.sub(rf"(\d+(?:[.,]\d+)?)\s*({unit_pattern})(?!\w)", expand_unit, text)
    return " ".join(text.split())


def speak_neural(root: Path, voice: NeuralVoice, text: str, rate: float, volume: float,
                 output: str | None, stop: threading.Event) -> str:
    if not text:
        return "completed"
    with tempfile.TemporaryDirectory(prefix="jarvis-tts-") as temp:
        started = monotonic()
        wav = Path(temp) / "speech.wav"
        command = [str(piper_python(root)), "-X", "utf8", "-m", "piper",
                   "-m", str(model_path(root, voice)), "-f", str(wav),
                   "--length-scale", str(1.0 / rate)]
        deadline = monotonic() + SYNTHESIS_TIMEOUT
        data = (text + "\n").encode("utf-8")
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
            try:
                while not stop.is_set() and monotonic() < deadline:
                    try:
                        _, stderr = process.communicate(data, timeout=0.08)
                        if process.returncode:
                            detail = stderr.decode("utf-8", errors="replace").strip().splitlines()
                            message = detail[-1] if detail else "no diagnostic"
                            raise RuntimeError(f"Piper failed ({process.returncode}): {message}")
                        break
                    except subprocess.TimeoutExpired:
                        data = None
                else:
                    if stop.is_set():
                        return "interrupted"
                    raise TimeoutError("Piper synthesis timed out")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
        log.info("Piper synthesis: voice=%s elapsed_ms=%.0f", voice.model_id, (monotonic() - started) * 1000)
        return _play_wave(wav, volume, output, stop)


def _play_wave(path: Path, volume: float, output: str | None, stop: threading.Event) -> str:
    import numpy as np
    import sounddevice as sd

    device = resolve_device(output, list_devices("output", sd)) if output else None
    played = False
    try:
        with wave.open(str(path), "rb") as reader:
            if reader.getnchannels() != 1 or reader.getsampwidth() != 2 or not reader.getnframes():
                raise ValueError("Voice engine returned an invalid mono PCM file")
            rate = reader.getframerate()
            with sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16", latency="low",
                                    device=device.index if device else None) as stream:
                while not stop.is_set():
                    data = reader.readframes(max(1, rate // 25))
                    if not data:
                        return "completed"
                    audio = np.frombuffer(data, dtype="<i2").astype(np.float32)
                    played = True
                    stream.write((audio * volume).astype(np.int16).tobytes())
                stream.abort()
    except Exception as exc:
        if played:
            raise SpeechPlaybackError("Voice output failed during playback") from exc
        raise
    return "interrupted"
