"""Сглаживание, не зависящее от частоты кадров (экспоненциальное приближение к цели)."""
from __future__ import annotations

import math


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def smooth_factor(dt: float, tau: float) -> float:
    """Доля пути к цели за dt при постоянной времени tau (секунды)."""
    if tau <= 0.0:
        return 1.0
    return 1.0 - math.exp(-max(dt, 0.0) / tau)


class Smoothed:
    """Величина, плавно догоняющая цель; одинаково ведёт себя на 15 и на 120 FPS."""

    def __init__(self, value: float = 0.0, tau: float = 0.25) -> None:
        self.value = value
        self.tau = tau

    def update(self, target: float, dt: float, tau: float | None = None) -> float:
        self.value += (target - self.value) * smooth_factor(dt, self.tau if tau is None else tau)
        return self.value


class AttackRelease:
    """Быстро растёт, медленно спадает — для уровня звука."""

    def __init__(self, attack: float = 0.04, release: float = 0.25) -> None:
        self.value = 0.0
        self._attack = attack
        self._release = release

    def update(self, target: float, dt: float) -> float:
        tau = self._attack if target > self.value else self._release
        self.value += (target - self.value) * smooth_factor(dt, tau)
        return self.value
