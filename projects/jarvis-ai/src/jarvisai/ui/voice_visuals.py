"""Соответствие фазы голосового диалога и анимации центральной кнопки (чистая логика, без Qt).

Фазу выдаёт `VoiceController`; здесь — только таблица «фаза → вид» и «фаза → состояние сферы». Своей машины
состояний и таймеров нет: кадры анимации идут от единого таймера главного окна (`MainWindow._tick`).
"""
from __future__ import annotations

from enum import Enum

from jarvisai.core.types import AssistantState
from jarvisai.voice.phase import VoicePhase


class ButtonAnimation(str, Enum):
    CALM = "calm"                          # ожидание wake-word: спокойная кнопка, без кадров
    PROCESSING_RING = "processing_ring"    # wake услышан: вращающееся сегментное кольцо (НЕ микрофон)
    SPEAK_PULSE = "speak_pulse"            # подтверждение звучит: мягкие расходящиеся кольца
    LISTEN_WAVE = "listen_wave"            # ждём команду: столбики по реальному уровню микрофона
    COMMAND_ORBIT = "command_orbit"        # разбор/выполнение команды: дуга-«орбита»
    RESPONSE_WAVE = "response_wave"        # озвучивание результата: «эквалайзер»
    ERROR_FLASH = "error_flash"


PHASE_ANIMATION: dict[VoicePhase, ButtonAnimation] = {
    VoicePhase.STANDBY: ButtonAnimation.CALM,
    VoicePhase.WAKE_ACK_PROCESSING: ButtonAnimation.PROCESSING_RING,
    VoicePhase.ACK_SPEAKING: ButtonAnimation.SPEAK_PULSE,
    VoicePhase.COMMAND_LISTENING: ButtonAnimation.LISTEN_WAVE,
    VoicePhase.COMMAND_PROCESSING: ButtonAnimation.COMMAND_ORBIT,
    VoicePhase.RESPONSE_SPEAKING: ButtonAnimation.RESPONSE_WAVE,
    VoicePhase.ERROR: ButtonAnimation.ERROR_FLASH,
}

_STATE_ANIMATION: dict[AssistantState, ButtonAnimation] = {
    AssistantState.IDLE: ButtonAnimation.CALM,
    AssistantState.LISTENING: ButtonAnimation.LISTEN_WAVE,
    AssistantState.THINKING: ButtonAnimation.COMMAND_ORBIT,
    AssistantState.ACTING: ButtonAnimation.COMMAND_ORBIT,
    AssistantState.SPEAKING: ButtonAnimation.RESPONSE_WAVE,
    AssistantState.ERROR: ButtonAnimation.ERROR_FLASH,
}

# Анимации, которым нужны кадры; у CALM таймер кнопку не перерисовывает (нет лишней нагрузки на CPU/GPU).
NEEDS_FRAMES = frozenset(a for a in ButtonAnimation if a is not ButtonAnimation.CALM)


def animation_for(phase: VoicePhase, state: AssistantState = AssistantState.IDLE) -> ButtonAnimation:
    """Вид кнопки. Пока контроллер фазу не выдавал (демо-режим), вид берётся из грубого состояния ассистента."""
    if phase is VoicePhase.STANDBY:
        return _STATE_ANIMATION.get(state, ButtonAnimation.CALM)
    return PHASE_ANIMATION[phase]


def engine_state_for(phase: VoicePhase, state: AssistantState) -> AssistantState:
    """Состояние сферы. Подготовка подтверждения не должна выглядеть как слушание команды."""
    if phase is VoicePhase.WAKE_ACK_PROCESSING:
        return AssistantState.THINKING
    if phase is VoicePhase.ACK_SPEAKING:
        return AssistantState.SPEAKING
    return state


def phase_text_keys(phase: VoicePhase) -> tuple[str, str] | None:
    """Ключи i18n (заголовок, подсказка) для фаз со своим текстом; для остальных — обычные тексты состояния."""
    if phase is VoicePhase.WAKE_ACK_PROCESSING:
        return "mic.phase.wake_ack", "mic.phase.wake_ack.hint"
    if phase is VoicePhase.ACK_SPEAKING:
        return "mic.phase.ack_speaking", "mic.phase.ack_speaking.hint"
    return None
