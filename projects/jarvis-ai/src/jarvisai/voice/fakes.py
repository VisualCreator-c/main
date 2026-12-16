"""Заглушки голосовых устройств для тестов и режима разработки (`JARVISAI_VOICE_FAKE=1`).

Это не «имитация работы в продукте»: в обычном запуске ничего отсюда не используется. Заглушки
позволяют проверять конвейер, IPC и запуск/остановку воркера без микрофона, Vosk и Windows.
Настоящее распознавание, микрофон и SAPI5 заглушки не проверяют.
"""
from __future__ import annotations

import queue
import threading
from typing import Any

import numpy as np

from jarvisai.voice.audio_in import DeviceInfo
from jarvisai.voice.stt import SttResult, Word
from jarvisai.voice.vad import FRAME, SAMPLE_RATE


def speech_like(seconds: float, amp: float = 0.25, f0: float = 140.0, seed: int = 1) -> np.ndarray:
    """Синтетический «голос»: гармоники основного тона с медленной амплитудной модуляцией (int16)."""
    n = int(seconds * SAMPLE_RATE)
    t = np.arange(n) / SAMPLE_RATE
    # огибающая «форманты»: энергия в основном 400–2500 Гц, как у гласных
    sig = sum(np.sin(2 * np.pi * f0 * k * t) * np.exp(-(((f0 * k) - 800.0) / 700.0) ** 2) for k in range(1, 24))
    sig *= 0.6 + 0.4 * np.sin(2 * np.pi * 3.5 * t)
    sig = sig / np.max(np.abs(sig)) * amp
    return (sig * 32767).astype(np.int16)


def silence(seconds: float, noise: float = 0.002, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(seconds * SAMPLE_RATE)
    return (rng.normal(0.0, noise, n) * 32767).astype(np.int16)


def frames(samples: np.ndarray) -> list[np.ndarray]:
    n = len(samples) // FRAME
    return [samples[i * FRAME:(i + 1) * FRAME] for i in range(n)]


def make_result(text: str, lang: str = "ru", conf: float = 0.95, word_sec: float = 0.35) -> SttResult:
    words, t = [], 0.0
    for w in text.split():
        words.append(Word(w, conf, t, t + word_sec))
        t += word_sec + 0.05
    return SttResult(text, conf if words else 0.0, tuple(words), lang)


class FakeSpeechScript:
    """Очередь «того, что сказал пользователь»: распознаватели-заглушки берут тексты отсюда."""

    def __init__(self) -> None:
        self._q: list[SttResult] = []
        self._lock = threading.Lock()

    def say(self, text: str, lang: str = "ru", conf: float = 0.95) -> None:
        with self._lock:
            self._q.append(make_result(text, lang, conf))

    last: SttResult | None = None          # последняя выданная фраза (для «второго мнения» wake-guard)

    def pop(self) -> SttResult | None:
        with self._lock:
            item = self._q.pop(0) if self._q else None
            if item is not None:
                self.last = item
            return item

    def peek_text(self) -> str:
        with self._lock:
            return self._q[0].text if self._q else ""


class FakeRecognizer:
    def __init__(self, script: FakeSpeechScript, lang: str) -> None:
        self._script, self._lang = script, lang
        self._loud = 0

    def accept(self, pcm: bytes) -> bool:
        x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
        if float(np.sqrt(np.mean(x * x))) > 0.02:
            self._loud += 1
        return False

    def partial(self) -> str:
        return self._script.peek_text().split(" ")[0] if self._loud >= 8 else ""

    def result(self) -> SttResult:
        return self.final()

    def reset(self) -> None:
        self._loud = 0

    def final(self) -> SttResult:
        loud, self._loud = self._loud, 0
        if loud < 3:
            return SttResult(lang=self._lang)
        res = self._script.pop()
        if res is None:
            return SttResult(lang=self._lang)
        return SttResult(res.text, res.conf, res.words, res.lang or self._lang)


class _EchoRecognizer:
    """Второе мнение в тестах: слышит ту же фразу, что и wake-распознаватель, и не расходует очередь."""

    def __init__(self, script: FakeSpeechScript, lang: str) -> None:
        self._script, self._lang = script, lang

    def accept(self, pcm: bytes) -> bool:
        return False

    def final(self) -> SttResult:
        last = self._script.last
        return SttResult(last.text, last.conf, last.words, last.lang or self._lang) if last else SttResult(lang=self._lang)


class FakeBackend:
    def __init__(self, script: FakeSpeechScript | None = None, languages: tuple[str, ...] = ("ru", "en"),
                 vocabulary: set[str] | None = None) -> None:
        self.script = script or FakeSpeechScript()
        self._langs = list(languages)
        self._vocab = vocabulary
        self._loaded: list[str] = []
        self.created: list[tuple[str, tuple[str, ...] | None]] = []

    def available_languages(self) -> list[str]:
        return list(self._langs)

    def load(self, lang: str) -> None:
        if lang not in self._langs:
            raise FileNotFoundError(lang)
        if lang not in self._loaded:
            self._loaded.append(lang)

    def unload(self, lang: str) -> None:
        if lang in self._loaded:
            self._loaded.remove(lang)

    def loaded(self) -> list[str]:
        return list(self._loaded)

    def recognizer(self, lang: str, grammar: list[str] | None = None) -> FakeRecognizer:
        self.load(lang)
        self.created.append((lang, tuple(grammar) if grammar else None))
        return FakeRecognizer(self.script, lang)

    def verification_recognizer(self, lang: str) -> _EchoRecognizer:
        return _EchoRecognizer(self.script, lang)

    def vocabulary(self, lang: str) -> set[str] | None:
        return self._vocab

    def supports_dynamic_grammar(self, lang: str) -> bool:
        return False


class FakeMic:
    """Источник звука-заглушка: блоки кладутся тестом/воркером; без данных отдаёт тишину по таймеру."""

    def __init__(self, fail_open: Exception | None = None, silence_when_idle: bool = True) -> None:
        self._q: queue.Queue[np.ndarray] = queue.Queue()
        self.fail_open = fail_open
        self.opened = False
        self._lost = False
        self.idle_silence = silence_when_idle
        self._noise = silence(10.0)
        self._pos = 0

    @property
    def lost(self) -> bool:
        return self._lost

    def open(self) -> None:
        if self.fail_open is not None:
            raise self.fail_open
        self.opened, self._lost = True, False

    def close(self) -> None:
        self.opened = False

    def push(self, samples: np.ndarray) -> None:
        for f in frames(samples):
            self._q.put(f)

    def drop(self) -> None:
        self._lost = True

    def read(self, timeout: float = 0.1) -> np.ndarray | None:
        try:
            return self._q.get(timeout=timeout if not self.idle_silence else 0.02)
        except queue.Empty:
            if not self.idle_silence or self._lost:
                return None
            self._pos = (self._pos + FRAME) % (len(self._noise) - FRAME)
            return self._noise[self._pos:self._pos + FRAME]


FAKE_INPUTS = [DeviceInfo(0, "Fake Microphone", True), DeviceInfo(1, "Fake USB Headset")]
FAKE_OUTPUTS = [DeviceInfo(0, "Fake Speakers", True), DeviceInfo(1, "Fake Headphones")]


class FakeTtsEngine:
    """SAPI-заглушка: «говорит» заданное время, помнит всё сказанное."""

    def __init__(self, voices: list[Any] | None = None, seconds: float = 0.15, fail: bool = False) -> None:
        from jarvisai.voice.tts import VoiceInfo
        self._voices = voices if voices is not None else [
            VoiceInfo("fake-ru", "Fake Irina", "ru"), VoiceInfo("fake-en", "Fake David", "en")]
        self.seconds = seconds
        self.fail = fail
        self.spoken: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self.rate, self.volume, self.voice_id, self.output = 0, 100, None, None

    def voices(self):
        return list(self._voices)

    def outputs(self) -> list[str]:
        return [d.name for d in FAKE_OUTPUTS]

    def configure(self, voice_id: str | None, rate: int, volume: int, output: str | None) -> None:
        self.voice_id, self.rate, self.volume, self.output = voice_id, rate, volume, output

    def speak(self, text: str) -> str:
        if self.fail:
            raise RuntimeError("fake tts failure")
        self.spoken.append({"text": text, "voice": self.voice_id, "rate": self.rate, "volume": self.volume,
                            "output": self.output})
        interrupted = self._stop.wait(self.seconds)
        self._stop.clear()
        return "interrupted" if interrupted else "completed"

    def stop(self) -> None:
        self._stop.set()

    def close(self) -> None:
        pass
