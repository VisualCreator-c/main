"""Stage 6.4G — явные фазы голосового взаимодействия (без Qt, потоков и звука).

`VoiceController` — единственный источник истины: он вычисляет фазу из своих настоящих внутренних данных
(ActivationMachine, идентификатор озвучивания, Core занят/нет) и отправляет её в UI сигналом
`set_voice_phase`. Интерфейс только отображает фазу; собственной машины состояний в нём нет.

    STANDBY ── wake ──► WAKE_ACK_PROCESSING ── TTS(ack) начат ──► ACK_SPEAKING ── TTS_DONE ──► COMMAND_LISTENING
    COMMAND_LISTENING ── final(команда) ──► COMMAND_PROCESSING ── ответ ──► RESPONSE_SPEAKING ── TTS_DONE ──► STANDBY
    COMMAND_LISTENING ── тайм-аут / ошибка / остановка ──► STANDBY
"""
from __future__ import annotations

from enum import Enum


class VoicePhase(str, Enum):
    STANDBY = "standby"                          # ждём wake-word (или голос выключен)
    WAKE_ACK_PROCESSING = "wake_ack_processing"  # wake услышан, подтверждение готовится; микрофон команду НЕ ждёт
    ACK_SPEAKING = "ack_speaking"                # звучит короткое подтверждение («Да, сэр?»)
    COMMAND_LISTENING = "command_listening"      # подтверждение отзвучало (или кнопка): ждём команду
    COMMAND_PROCESSING = "command_processing"    # Core разбирает и выполняет команду
    RESPONSE_SPEAKING = "response_speaking"      # звучит результат команды
    ERROR = "error"                              # короткая индикация сбоя (сбрасывается самим контроллером)

    # Синонимы из ТЗ: IDLE / WAKE_WORD_STANDBY — то же самое, что STANDBY.
    IDLE = "standby"
    WAKE_WORD_STANDBY = "standby"
    ACKNOWLEDGEMENT_SPEAKING = "ack_speaking"


# Фазы, в которых микрофон не должен показываться «записывающим» команду.
NOT_LISTENING = frozenset({VoicePhase.STANDBY, VoicePhase.WAKE_ACK_PROCESSING, VoicePhase.ACK_SPEAKING,
                           VoicePhase.COMMAND_PROCESSING, VoicePhase.RESPONSE_SPEAKING, VoicePhase.ERROR})
