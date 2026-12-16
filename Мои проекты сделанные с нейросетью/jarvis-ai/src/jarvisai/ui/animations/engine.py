"""Движок анимации: единый шаг для фона, частиц, дождя, сферы. Не зависит от Qt.

Qt-виджеты только рисуют то, что лежит в FrameState. Благодаря этому вся логика
(сглаживание за курсором, состояния сферы, экономия ресурсов) проверяется тестами.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from jarvisai.core.types import AssistantState
from jarvisai.settings.schema import MAX_SNOW_DENSITY, AppSettings
from jarvisai.ui.animations.fields import ParticleField, RainField
from jarvisai.ui.animations.governor import FpsMeter, QualityGovernor
from jarvisai.ui.animations.smoothing import Smoothed, clamp
from jarvisai.ui.animations.sphere_model import SphereModel, SphereParams

MAX_PARTICLES = 150
DEFAULT_SNOWFLAKES = 130
MAX_SNOWFLAKES = DEFAULT_SNOWFLAKES * MAX_SNOW_DENSITY // 100
MAX_RAIN_COLUMNS = 80
ECO_FPS = 20          # потолок частоты кадров в режиме экономии ресурсов
DEFAULT_FOCUS = (0.50, 0.45)
MAX_DT = 0.1  # после паузы/сворачивания не даём анимации «прыгнуть»


@dataclass(frozen=True)
class AnimationConfig:
    fps: int
    animated: bool          # False — статичная картинка, таймер не нужен
    particle_count: int
    rain_columns: int
    sphere_points: int
    sphere_nodes: int       # узлы «паутины» на сфере
    nebula: bool            # дрейфующие туманности (самый дорогой декор фона)
    adaptive: bool          # в простое снижать частоту кадров (см. policy.py)
    glow: float             # 0..1
    speed: float            # множитель скорости
    winter: bool = False

    @staticmethod
    def from_settings(s: AppSettings) -> "AnimationConfig":
        perf, look = s.performance, s.appearance
        eco = perf.eco_mode
        scale = perf.animation_intensity * (0.4 if eco else 1.0)
        limit = perf.fps_limit
        particles_enabled, particle_count = (
            (look.winter_snow, DEFAULT_SNOWFLAKES * look.winter_snow_density / 100)
            if look.winter_theme else (look.particles, MAX_PARTICLES))
        return AnimationConfig(
            fps=min(limit, ECO_FPS) if eco else limit,
            animated=perf.animation_intensity > 0.0,
            particle_count=int(particle_count * scale) if particles_enabled else 0,
            rain_columns=int(MAX_RAIN_COLUMNS * scale) if look.digital_rain and not look.winter_theme else 0,
            sphere_points=260 if eco else 520,
            sphere_nodes=90 if eco else 170,
            nebula=(not eco) and scale >= 0.6,
            adaptive=perf.adaptive_fps,
            glow=look.glow_intensity,
            speed=look.animation_speed,
            winter=look.winter_theme,
        )


@dataclass(frozen=True)
class FrameState:
    focus: tuple[float, float]                         # самая яркая область фона (0..1)
    particles: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]  # xy, alpha, размер, глубина
    rain: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]  # x, голова, длина, alpha, глубина
    sphere: SphereParams
    t: float                                           # время симуляции, с (для дрейфа декора)
    quality: float
    fps: float | None


class AnimationEngine:
    def __init__(self, config: AnimationConfig, seed: int | None = None) -> None:
        self._config = config
        self._particles = ParticleField(MAX_PARTICLES, seed)
        self._snowflakes = ParticleField(MAX_SNOWFLAKES, seed)
        self._rain = RainField(MAX_RAIN_COLUMNS, None if seed is None else seed + 1)
        self._sphere = SphereModel()
        self._fx = Smoothed(DEFAULT_FOCUS[0], 0.35)
        self._fy = Smoothed(DEFAULT_FOCUS[1], 0.35)
        self._gov = QualityGovernor()
        self._fps = FpsMeter()
        self._sphere_params = self._sphere.step(0.0, 0.0)
        self._time = 0.0
        self.state = self._build_state()

    # ---- управление ----
    @property
    def config(self) -> AnimationConfig:
        return self._config

    def set_config(self, config: AnimationConfig) -> None:
        self._config = config
        self._gov.reset()

    def set_state(self, state: AssistantState) -> None:
        self._sphere.set_state(state)

    @property
    def assistant_state(self) -> AssistantState:
        return self._sphere.state

    def pause(self) -> None:
        """Вызывается при сворачивании: сбрасываем замеры, чтобы FPS не искажался паузой."""
        self._fps.reset()

    # ---- шаг ----
    def step(self, dt: float, cursor: tuple[float, float] | None = None, level: float = 0.0,
             frame_cost_ms: float | None = None, field_dt: float | None = None) -> FrameState:
        """Один кадр. field_dt — накопленное время для частиц и дождя: они обновляются только на
        «тиках фона» (реже, чем сфера), поэтому двигаются на весь накопленный интервал."""
        dt = clamp(dt, 0.0, MAX_DT)
        field_dt = dt if field_dt is None else clamp(field_dt, 0.0, 4 * MAX_DT)
        cfg = self._config
        if frame_cost_ms is not None and cfg.animated:
            self._gov.update(frame_cost_ms, cfg.fps, dt)
        self._fps.tick(dt)
        sim_dt = dt * cfg.speed
        self._time += sim_dt
        target = DEFAULT_FOCUS if cursor is None else (clamp(cursor[0], 0.0, 1.0),
                                                       clamp(cursor[1], 0.0, 1.0))
        self._fx.update(target[0], dt)
        self._fy.update(target[1], dt)
        if field_dt > 0.0:
            field = self._snowflakes if cfg.winter else self._particles
            field.step(field_dt, cfg.speed, falling=cfg.winter)
            self._rain.step(field_dt, cfg.speed)
        self._sphere_params = self._sphere.step(sim_dt, level)
        self.state = self._build_state()
        return self.state

    def _build_state(self) -> FrameState:
        cfg, q, sp = self._config, self._gov.quality, self._sphere_params
        field = self._snowflakes if cfg.winter else self._particles
        glow_gain = max(0.25, cfg.glow / 0.7)  # ползунок 0.7 = «как задумано»
        return FrameState(
            focus=(self._fx.value, self._fy.value),
            particles=field.snapshot(int(cfg.particle_count * q)),
            rain=self._rain.streaks(int(cfg.rain_columns * q)),
            sphere=replace(sp, glow=clamp(sp.glow * glow_gain, 0.0, 1.0)),
            t=self._time,
            quality=q,
            fps=self._fps.fps if cfg.animated else None,
        )
