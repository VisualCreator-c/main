"""Микшер голосов: складывает несколько одновременных звуков в стерео-поток.

* у каждого звука своя громкость и панорама (-1 слева … +1 справа; равная мощность);
* общая громкость (`set_master`) применяется при выдаче каждого блока и плавно (линейный разгон
  внутри блока) — ползунок меняет и УЖЕ играющие звуки, без «ступенек» и щелчков.
"""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass

import numpy as np

_RELEASE_FRAMES = 352  # about 8 ms at 44.1 kHz


@dataclass
class _Voice:
    data: np.ndarray
    left: float
    right: float
    group: str | None
    position: int = 0
    release: int | None = None


class Mixer:
    def __init__(self, max_voices: int = 10) -> None:
        self._voices: list[_Voice] = []
        self._max = max_voices
        self._lock = threading.Lock()     # render() вызывается из потока звуковой библиотеки
        self._master_target = 1.0
        self._master_now = 1.0

    def set_master(self, gain: float, immediate: bool = False) -> None:
        """immediate=True — без плавного перехода (поток ещё не запущен, слышать нечего)."""
        with self._lock:
            self._master_target = float(max(0.0, min(1.0, gain)))
            if immediate:
                self._master_now = self._master_target

    def play(self, data: np.ndarray, gain: float = 1.0, pan: float = 0.0, *, group: str | None = None) -> None:
        angle = (max(-1.0, min(1.0, float(pan))) + 1.0) * math.pi / 4.0
        gl, gr = gain * math.sqrt(2.0) * math.cos(angle), gain * math.sqrt(2.0) * math.sin(angle)
        with self._lock:
            if group is not None:
                self._release(group)
            self._voices.append(_Voice(data, gl, gr, group))
            if len(self._voices) > self._max:
                del self._voices[0]

    def fade_out(self, group: str | None = None) -> None:
        with self._lock:
            self._release(group)

    def _release(self, group: str | None) -> None:
        if group is None:
            releasing = self._voices
        else:
            releasing = [voice for voice in self._voices if voice.group == group]
        for voice in releasing:
            if not voice.position:
                voice.release = 0
            elif voice.release is None:
                voice.release = _RELEASE_FRAMES
        self._voices = [voice for voice in self._voices if voice.release != 0]

    def active(self) -> bool:
        with self._lock:
            return bool(self._voices)

    def clear(self) -> None:
        with self._lock:
            self._voices.clear()

    def render(self, frames: int) -> np.ndarray:
        """Следующие `frames` отсчётов: форма (frames, 2), float32, в пределах [-1, 1]."""
        out = np.zeros((frames, 2), dtype=np.float32)
        with self._lock:
            alive = []
            for voice in self._voices:
                pos = voice.position
                limit = frames if voice.release is None else min(frames, voice.release)
                chunk = voice.data[pos:pos + limit]
                n = len(chunk)
                if voice.release is not None:
                    fade = (voice.release - 1 - np.arange(n, dtype=np.float32)) / (_RELEASE_FRAMES - 1)
                    chunk = chunk * (fade[:, None] if chunk.ndim == 2 else fade)
                    voice.release -= n
                if chunk.ndim == 1:
                    out[:n, 0] += chunk * voice.left
                    out[:n, 1] += chunk * voice.right
                else:
                    out[:n, 0] += chunk[:, 0] * voice.left
                    out[:n, 1] += chunk[:, 1] * voice.right
                voice.position += n
                if voice.position < len(voice.data) and voice.release != 0:
                    alive.append(voice)
            self._voices = alive
            start, end = self._master_now, self._master_target
            self._master_now = end
        if start != end and frames > 0:
            out *= np.linspace(start, end, frames, dtype=np.float32)[:, None]
        elif end != 1.0:
            out *= np.float32(end)
        np.clip(out, -1.0, 1.0, out=out)
        return out
