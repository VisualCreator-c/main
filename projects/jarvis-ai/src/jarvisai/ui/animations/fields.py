"""Поля частиц и «цифрового дождя» в нормированных координатах экрана (0..1).
У каждого элемента есть глубина (0 — далеко, 1 — близко): влияет на размер, яркость,
скорость и параллакс за курсором — фон получается объёмным."""
from __future__ import annotations

import numpy as np


class ParticleField:
    def __init__(self, count: int, seed: int | None = None) -> None:
        rng = np.random.default_rng(seed)
        self.count = count
        self.pos = rng.random((count, 2))
        self.depth = 0.25 + rng.random(count) * 0.75
        angle = rng.random(count) * 2.0 * np.pi
        speed = (0.003 + rng.random(count) * 0.011) * (0.5 + self.depth)   # доли экрана в секунду
        self.vel = np.stack([np.cos(angle), np.sin(angle) * 0.6], axis=1) * speed[:, None]
        self.phase = rng.random(count) * 2.0 * np.pi
        self.freq = 0.4 + rng.random(count) * 1.2
        self.size = (0.9 + rng.random(count) * 1.8) * (0.55 + 0.75 * self.depth)  # радиус, px
        self._t = 0.0

    def step(self, dt: float, speed: float = 1.0, *, falling: bool = False) -> None:
        elapsed = dt * speed
        self._t += elapsed
        if falling:
            self.pos[:, 0] += self.vel[:, 0] * elapsed
            self.pos[:, 1] += (0.009 + 0.023 * self.depth) * elapsed
        else:
            self.pos += self.vel * elapsed
        self.pos %= 1.0

    def snapshot(self, active: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """(xy, alpha 0..1, размер, глубина) для первых `active` частиц."""
        k = max(0, min(active, self.count))
        tw = 0.5 + 0.5 * np.sin(self._t * self.freq[:k] + self.phase[:k])
        alpha = (0.30 + 0.70 * tw) * (0.45 + 0.55 * self.depth[:k])
        return self.pos[:k], alpha, self.size[:k], self.depth[:k]


class RainField:
    """Вертикальные пунктирные потоки; ближние — ярче, толще и быстрее."""

    def __init__(self, columns: int, seed: int | None = None) -> None:
        self._rng = np.random.default_rng(seed)
        self.columns = columns
        r = self._rng
        self.x = (np.arange(columns) + r.random(columns)) / max(columns, 1)
        self.depth = r.random(columns)
        self.length = (0.10 + r.random(columns) * 0.25) * (0.7 + 0.6 * self.depth)
        self.head = r.random(columns) * (1.0 + self.length)
        self.speed = (0.04 + r.random(columns) * 0.085) * (0.6 + 0.8 * self.depth)
        self.alpha = (0.30 + r.random(columns) * 0.45) * (0.5 + 0.5 * self.depth)

    def step(self, dt: float, speed: float = 1.0) -> None:
        self.head += self.speed * dt * speed
        done = (self.head - self.length) > 1.0
        n = int(done.sum())
        if n:
            r = self._rng
            self.length[done] = (0.10 + r.random(n) * 0.25) * (0.7 + 0.6 * self.depth[done])
            self.head[done] = -r.random(n) * 0.3
            self.speed[done] = (0.04 + r.random(n) * 0.085) * (0.6 + 0.8 * self.depth[done])
            self.alpha[done] = (0.30 + r.random(n) * 0.45) * (0.5 + 0.5 * self.depth[done])

    def streaks(self, active: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """(x, голова, длина, alpha, глубина) для первых `active` потоков."""
        k = max(0, min(active, self.columns))
        # Sample the entire width even when adaptive quality reduces the count.
        idx = np.linspace(0, self.columns - 1, k, dtype=int) if k else np.array([], dtype=int)
        if k == 1:
            idx[0] = self.columns // 2
        return self.x[idx], self.head[idx], self.length[idx], self.alpha[idx], self.depth[idx]
