"""Измерение FPS и автоматическое снижение качества, если кадры не укладываются в бюджет."""
from __future__ import annotations

from jarvisai.ui.animations.smoothing import clamp


class FpsMeter:
    """Сглаженный FPS по времени между кадрами."""

    def __init__(self, smoothing: float = 0.9) -> None:
        self._k = smoothing
        self._avg_dt: float | None = None

    def tick(self, dt: float) -> None:
        if dt <= 0.0:
            return
        self._avg_dt = dt if self._avg_dt is None else self._k * self._avg_dt + (1 - self._k) * dt

    def reset(self) -> None:
        self._avg_dt = None

    @property
    def fps(self) -> float | None:
        return None if not self._avg_dt else 1.0 / self._avg_dt


class QualityGovernor:
    """Если среднее время кадра превышает бюджет — снижаем долю эффектов; при запасе —
    медленно возвращаем. Работает по реальным замерам, а не по догадкам."""

    def __init__(self, min_quality: float = 0.3) -> None:
        self.quality = 1.0
        self._min = min_quality
        self._cost_avg: float | None = None

    def update(self, frame_cost_ms: float, target_fps: int, dt: float) -> float:
        self._cost_avg = (frame_cost_ms if self._cost_avg is None
                          else 0.9 * self._cost_avg + 0.1 * frame_cost_ms)
        # Бюджет не строже, чем для 60 FPS: при лимите 120 кадр на CPU всё равно не уложится
        # в 6,7 мс, и регулятор без толку срезал бы эффекты.
        budget = 1000.0 / min(max(target_fps, 1), 60) * 0.8
        if self._cost_avg > budget:
            self.quality -= 0.15 * dt          # ≈ −15 % качества в секунду под нагрузкой
        elif self._cost_avg < budget * 0.5:
            self.quality += 0.05 * dt          # восстановление втрое медленнее
        self.quality = clamp(self.quality, self._min, 1.0)
        return self.quality

    def reset(self) -> None:
        self.quality = 1.0
        self._cost_avg = None
