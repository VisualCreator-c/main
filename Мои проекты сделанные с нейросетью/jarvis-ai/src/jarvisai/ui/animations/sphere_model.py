"""Модель анимации сферы: состояние ассистента → свечение, пульс, вращение и «эффекты состояний»
(волны при прослушивании, сканер при выполнении, вращающееся кольцо при обработке, аудио-кольцо
при речи). Веса эффектов плавно нарастают и гаснут при смене состояния."""
from __future__ import annotations

import math
from dataclasses import dataclass

from jarvisai.core.types import AssistantState
from jarvisai.ui.animations.smoothing import AttackRelease, Smoothed, clamp

MAX_RIPPLES = 4
RIPPLE_LIFETIME = 1.3  # секунд


@dataclass(frozen=True)
class SphereParams:
    glow: float        # 0..1 яркость свечения
    pulse: float       # относительное изменение радиуса (≈ −0.05..+0.15)
    yaw: float         # угол вращения, рад
    ring_phase: float  # положение спутника на орбите, рад
    error_mix: float   # 0..1 примесь «тревожного» оттенка
    level: float       # сглаженный уровень звука 0..1
    fx_listen: float = 0.0   # веса эффектов 0..1
    fx_think: float = 0.0
    fx_act: float = 0.0
    fx_speak: float = 0.0
    arc_phase: float = 0.0   # вращение HUD-дуг, рад
    scan: float = 0.0        # положение сканирующей полосы 0..1
    wave_phase: float = 0.0  # фаза аудио-кольца и бегущих сигналов
    ripples: tuple[float, ...] = ()  # возраст кольцевых волн 0..1 (0 — только родилась)


@dataclass(frozen=True)
class _Target:
    glow: float
    breathe_amp: float
    breathe_hz: float
    rot_speed: float     # рад/с
    ring_speed: float    # рад/с
    level_gain: float    # вклад уровня звука в пульс
    error: float


_TARGETS: dict[AssistantState, _Target] = {
    AssistantState.IDLE:      _Target(0.55, 0.020, 0.25, 0.12, 0.20, 0.00, 0.0),
    AssistantState.LISTENING: _Target(0.85, 0.015, 0.60, 0.30, 0.45, 0.12, 0.0),
    AssistantState.THINKING:  _Target(0.75, 0.025, 0.90, 0.90, 1.20, 0.00, 0.0),
    AssistantState.ACTING:    _Target(0.92, 0.030, 1.20, 0.60, 0.80, 0.00, 0.0),
    AssistantState.SPEAKING:  _Target(0.82, 0.020, 1.50, 0.35, 0.50, 0.10, 0.0),
    AssistantState.ERROR:     _Target(0.50, 0.040, 3.00, 0.05, 0.10, 0.00, 1.0),
}
_FX_OF = {AssistantState.LISTENING: 0, AssistantState.THINKING: 1,
          AssistantState.ACTING: 2, AssistantState.SPEAKING: 3}


class SphereModel:
    def __init__(self) -> None:
        self._state = AssistantState.IDLE
        t = _TARGETS[self._state]
        self._glow = Smoothed(t.glow, 0.30)
        self._amp = Smoothed(t.breathe_amp, 0.30)
        self._hz = Smoothed(t.breathe_hz, 0.30)
        self._rot = Smoothed(t.rot_speed, 0.40)
        self._ring = Smoothed(t.ring_speed, 0.40)
        self._gain = Smoothed(t.level_gain, 0.20)
        self._err = Smoothed(t.error, 0.25)
        self._fx = [Smoothed(0.0, 0.30) for _ in range(4)]
        self._level = AttackRelease()
        self._yaw = 0.0
        self._ring_phase = 0.0
        self._breathe_phase = 0.0
        self._arc_phase = 0.0
        self._wave_phase = 0.0
        self._scan = 0.0
        self._ripples: list[float] = []
        self._ripple_timer = 0.0

    @property
    def state(self) -> AssistantState:
        return self._state

    def set_state(self, state: AssistantState) -> None:
        self._state = state

    def step(self, dt: float, level: float = 0.0) -> SphereParams:
        t = _TARGETS[self._state]
        glow = self._glow.update(t.glow, dt)
        amp = self._amp.update(t.breathe_amp, dt)
        hz = self._hz.update(t.breathe_hz, dt)
        rot = self._rot.update(t.rot_speed, dt)
        ring = self._ring.update(t.ring_speed, dt)
        gain = self._gain.update(t.level_gain, dt)
        err = self._err.update(t.error, dt)
        lvl = self._level.update(clamp(level, 0.0, 1.0), dt)
        active = _FX_OF.get(self._state)
        fx = [self._fx[i].update(1.0 if i == active else 0.0, dt) for i in range(4)]

        self._yaw = (self._yaw + rot * dt) % (2.0 * math.pi)
        self._ring_phase = (self._ring_phase + ring * dt) % (2.0 * math.pi)
        self._breathe_phase = (self._breathe_phase + 2.0 * math.pi * hz * dt) % (2.0 * math.pi)
        busy = fx[1] + fx[2]
        self._arc_phase = (self._arc_phase + dt * (0.5 + 1.6 * busy)) % (2.0 * math.pi)
        self._wave_phase = (self._wave_phase + dt * (2.0 + 4.0 * lvl)) % (2.0 * math.pi * 8)
        if busy > 0.05:
            self._scan = (self._scan + dt * 0.55) % 1.0

        # кольцевые волны: при прослушивании/речи — в такт звуку, в тишине — редко
        self._ripples = [a + dt / RIPPLE_LIFETIME for a in self._ripples]
        self._ripples = [a for a in self._ripples if a < 1.0]
        self._ripple_timer += dt
        if fx[0] + fx[3] > 0.5:
            interval = 0.30 if lvl > 0.4 else 1.5
            if self._ripple_timer >= interval:
                self._ripple_timer = 0.0
                self._ripples = (self._ripples + [0.0])[-MAX_RIPPLES:]

        pulse = amp * math.sin(self._breathe_phase) + gain * lvl
        return SphereParams(
            glow=clamp(glow + 0.10 * lvl, 0.0, 1.0), pulse=pulse, yaw=self._yaw,
            ring_phase=self._ring_phase, error_mix=clamp(err, 0.0, 1.0), level=lvl,
            fx_listen=fx[0], fx_think=fx[1], fx_act=fx[2], fx_speak=fx[3],
            arc_phase=self._arc_phase, scan=self._scan, wave_phase=self._wave_phase,
            ripples=tuple(self._ripples))
