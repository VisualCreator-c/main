"""VAD: адаптивный энергетический детектор речи (numpy, без зависимостей).

Почему не webrtcvad: колёса под новые версии Python на Windows не гарантированы, а лишняя
зависимость ради дешёвой задачи не нужна. Детектор считает на кадр 20 мс:
* уровень (дБ от полной шкалы) и «шум пола» — медленно подстраивается под фон, пока речи нет;
* долю энергии в полосе речи 300–3400 Гц — отсекает гул, щелчки и широкополосный шум;
* гистерезис: старт — несколько кадров подряд выше порога, конец — после паузы (hangover).
Чувствительность 0..1 сдвигает запас над шумом: 1.0 → 6 дБ, 0.0 → 18 дБ.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

SAMPLE_RATE = 16_000
FRAME = 320                       # 20 мс
FRAME_SEC = FRAME / SAMPLE_RATE
ABS_FLOOR_DB = -52.0              # ниже — всегда тишина (цифровой ноль, шум АЦП)
FLOOR_CAP_DB = -45.0              # потолок начальной оценки шума (иначе речь в первые 0,3 с калибрует «пол»)
BAND_MIN_RATIO = 0.35             # доля энергии 300–3400 Гц, ниже — не речь
_BAND = (300.0, 3400.0)


def margin_db(sensitivity: float) -> float:
    s = max(0.0, min(1.0, sensitivity))
    return 18.0 - 12.0 * s


def input_gain(sensitivity: float) -> float:
    """Цифровое усиление входа: 0.0 → −6 дБ, 0.5 → 0 дБ, 1.0 → +12 дБ."""
    s = max(0.0, min(1.0, sensitivity))
    db = -6.0 + 6.0 * (s / 0.5) if s <= 0.5 else 12.0 * (s - 0.5) / 0.5
    return 10.0 ** (db / 20.0)


def frame_db(frame: np.ndarray) -> float:
    """Уровень кадра int16 в дБ от полной шкалы."""
    x = frame.astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(x * x)) + 1e-9)
    return 20.0 * math.log10(rms)


def band_ratio(frame: np.ndarray) -> float:
    x = frame.astype(np.float32)
    x = x - x.mean()
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    total = float(spec.sum()) + 1e-9
    freqs = np.fft.rfftfreq(len(x), 1.0 / SAMPLE_RATE)
    sel = (freqs >= _BAND[0]) & (freqs <= _BAND[1])
    return float(spec[sel].sum()) / total


def level_from_db(db: float) -> float:
    """Для индикатора: −60 дБ → 0, −15 дБ → 1."""
    return max(0.0, min(1.0, (db + 60.0) / 45.0))


@dataclass
class VadEvent:
    kind: str          # "start" | "end"
    t: float           # время в секундах от начала потока


class Vad:
    """Потоковый детектор. `process(frame)` → список событий start/end и признак «сейчас речь»."""

    def __init__(self, sensitivity: float = 0.5, start_frames: int = 3, hangover_sec: float = 0.5) -> None:
        self.margin = margin_db(sensitivity)
        self.abs_floor_db = ABS_FLOOR_DB
        self.start_frames = max(1, start_frames)
        self.hangover_frames = max(1, int(round(hangover_sec / FRAME_SEC)))
        self.floor_db = -60.0
        self._primed = 0
        self._prime_ratio = 0.0
        self.in_speech = False
        self._above = 0
        self._below = 0
        self._n = 0
        self.last_db = -90.0
        self.avg_db = -90.0           # slow average of the frame level (used by `rebase`)

    def set_sensitivity(self, sensitivity: float) -> None:
        self.margin = margin_db(sensitivity)

    def set_hangover(self, seconds: float) -> None:
        self.hangover_frames = max(1, int(round(seconds / FRAME_SEC)))

    @property
    def threshold_db(self) -> float:
        return max(self.abs_floor_db, self.floor_db + self.margin)

    def reset(self) -> None:
        self.in_speech = False
        self._above = self._below = 0

    def rebase(self) -> None:
        """Treat the current sustained level as background noise (fan, AGC hiss, TV).

        Without this a steady sound that appears after calibration keeps the detector in the "speech" state
        forever: no new `start` events are produced, so the wake word is never heard until the sound stops.
        """
        self.floor_db = max(self.floor_db, self.avg_db)
        self.in_speech = False
        self._above = self._below = 0

    def process(self, frame: np.ndarray) -> tuple[list[VadEvent], bool]:
        db = frame_db(frame)
        self.last_db = db
        self.avg_db = db if self._n == 0 else self.avg_db + (db - self.avg_db) * 0.05
        t = self._n * FRAME_SEC
        self._n += 1
        events: list[VadEvent] = []
        # первые ~0,3 с только калибруем пол шума
        if self._primed < 15:
            self._primed += 1
            self.floor_db = db if self._primed == 1 else min(self.floor_db, 0.5 * (self.floor_db + db))
            self._prime_ratio += band_ratio(frame)
            if self._primed == 15 and self._prime_ratio / 15 >= 0.6:
                # похоже на голос (а не на ровный шум): заговорили сразу при открытии микрофона —
                # «пол» не должен стать громче речи
                self.floor_db = min(self.floor_db, FLOOR_CAP_DB)
            return events, False
        loud = db > self.threshold_db and band_ratio(frame) >= BAND_MIN_RATIO
        if not self.in_speech:
            if not loud:                                   # пол шума подстраивается только вне речи
                a = 0.2 if db < self.floor_db else 0.02
                self.floor_db += (db - self.floor_db) * a
            self._above = self._above + 1 if loud else 0
            if self._above >= self.start_frames:
                self.in_speech, self._below = True, 0
                events.append(VadEvent("start", max(0.0, t - (self.start_frames - 1) * FRAME_SEC)))
        else:
            keep = db > self.threshold_db - 3.0           # гистерезис: конец — когда заметно тише порога
            self._below = 0 if keep else self._below + 1
            if self._below >= self.hangover_frames:
                self.in_speech, self._above = False, 0
                events.append(VadEvent("end", t))
        return events, self.in_speech
