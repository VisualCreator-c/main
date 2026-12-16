"""Протокол обмена UI ↔ рабочие процессы: JSON, одно сообщение на строку (stdin/stdout).

Рабочие процессы запускаются как `JarvisAI.exe --worker <имя>`; со стороны UI читаются
через QProcess без дополнительных потоков.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

# Голосовой процесс
VOICE_START = "voice.start_listening"
VOICE_STOP = "voice.stop"
VOICE_WAKE = "voice.wake_detected"
VOICE_WAKE_IDLE = "voice.wake_idle"    # воркер → UI: после wake-word нет речи команды (одиночное «Джарвис»)
VOICE_EMERGENCY_STOP = "voice.emergency_stop"  # voice-worker → UI: exact high-confidence stop/стоп
VOICE_PARTIAL = "voice.partial"
VOICE_FINAL = "voice.final"
VOICE_LEVEL = "voice.level"          # уровень микрофона для индикатора и сферы
TTS_SPEAK = "tts.speak"
TTS_DONE = "tts.done"
# Дополнения этапа 4 (к готовым сообщениям выше; формат и кадрирование не менялись)
VOICE_CONFIG = "voice.config"        # UI → воркер: настройки (устройства, язык, чувствительность, TTS…)
VOICE_STATE = "voice.state"          # воркер → UI: waiting | listening | stopped | mic_lost
VOICE_DEVICES = "voice.devices"      # воркер → UI: списки микрофонов, устройств вывода и голосов
VOICE_LIST_DEVICES = "voice.list_devices"   # UI → воркер: запрос списков
VOICE_TEST_MIC = "voice.test_mic"    # UI → воркер: тест микрофона (уровень + текст, без передачи в Core)
TTS_STOP = "tts.stop"                # UI → воркер: прервать озвучивание
# Общие
WORKER_READY = "worker.ready"
WORKER_ERROR = "worker.error"
WORKER_SHUTDOWN = "worker.shutdown"

MAX_LINE_BYTES = 1_000_000


@dataclass(frozen=True)
class Message:
    type: str
    payload: dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    ts: float = field(default_factory=time.time)

    def encode(self) -> bytes:
        line = json.dumps({"type": self.type, "id": self.id, "ts": self.ts,
                           "payload": self.payload}, ensure_ascii=False, separators=(",", ":"))
        if "\n" in line:  # json.dumps не допускает перевод строки, но проверим инвариант
            raise ValueError("encoded message contains newline")
        return line.encode("utf-8") + b"\n"


def decode(line: bytes) -> Message:
    if len(line) > MAX_LINE_BYTES:
        raise ValueError("message too large")
    d = json.loads(line.decode("utf-8"))
    if not isinstance(d, dict) or "type" not in d:
        raise ValueError("malformed message")
    payload = d.get("payload", {})
    if not isinstance(payload, dict):
        raise ValueError("payload must be an object")
    return Message(str(d["type"]), payload, str(d.get("id", "")), float(d.get("ts", 0.0)))
