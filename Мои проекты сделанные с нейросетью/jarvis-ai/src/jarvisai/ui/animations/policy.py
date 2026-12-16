"""Политика частоты кадров: сколько кадров рисовать СЕЙЧАС.

Каждый тик таймера — это перерисовка окна и его показ системой (на Windows — композиция в DWM, то
есть работа видеокарты, даже если Qt рисует на процессоре). Поэтому число кадров в секунду напрямую
определяет нагрузку на GPU, и тратить его нужно только там, где глаз что-то выигрывает:

* простой (состояние «ожидание», мышь неподвижна)  — IDLE_FPS;
* мышь двигается, ассистент в ожидании              — HOVER_FPS (фон и свечение следуют за курсором);
* ассистент занят (слушает/думает/говорит/ошибка)   — полный лимит;
* лимит из настроек — потолок
  (см. AnimationConfig.from_settings);
* другая программа поверх — INACTIVE_FPS; страницы без сферы — OTHER_PAGE_FPS.
Окно, принадлежащее нашему приложению (например, диалог), НЕ считается «неактивным».
"""
from __future__ import annotations

from dataclasses import dataclass

from jarvisai.core.types import AssistantState

NORMAL_FPS_CAP = 60      # опорная «обычная» частота (потолок для частоты при наведении)
IDLE_FPS = 20            # простой без взаимодействия
HOVER_FPS = 45           # мышь двигается, ассистент в ожидании
OTHER_PAGE_FPS = 30      # настройки/чат: сфера скрыта
INACTIVE_FPS = 15        # пользователь переключился в другое приложение
BG_ACTIVE_FPS = 30       # частота обновления фона при взаимодействии
BG_IDLE_FPS = 20
INTERACTION_HOLD = 1.5   # секунд «после последнего движения мыши» считаем взаимодействием


@dataclass(frozen=True)
class FramePlan:
    fps: int         # частота таймера (кадры сферы)
    bg_every: int    # фон обновляется каждый N-й кадр


def plan_frames(limit: int, adaptive: bool, state: AssistantState, on_home: bool,
                app_active: bool, since_interaction: float) -> FramePlan:
    limit = max(1, int(limit))
    busy = state != AssistantState.IDLE
    interacting = since_interaction <= INTERACTION_HOLD
    idle = adaptive and not busy and not interacting
    fps = limit
    if not app_active:
        fps = min(fps, INACTIVE_FPS)
    elif idle:
        fps = min(fps, IDLE_FPS)
    elif adaptive and not busy:
        fps = min(fps, HOVER_FPS)
    if not on_home:
        fps = min(fps, OTHER_PAGE_FPS)
    bg_target = BG_IDLE_FPS if idle or not app_active else BG_ACTIVE_FPS
    every = 1 if not on_home else max(1, round(fps / bg_target))
    return FramePlan(fps=fps, bg_every=every)
