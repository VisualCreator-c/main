"""Общие типы: собственный формат намерений Jarvis Core, план, результат инструмента."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any, Mapping


class Risk(IntEnum):
    """Уровень риска действия (см. security/policy.py)."""

    SAFE = 0     # выполняется сразу
    CONFIRM = 1  # нужно подтверждение (голосом или кнопкой в UI)
    STRICT = 2   # подтверждение только кнопкой в UI (голос не принимается)


class AssistantState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    ACTING = "acting"
    SPEAKING = "speaking"
    ERROR = "error"


@dataclass(frozen=True)
class Intent:
    """Структурированное намерение: результат NLU для одной клаузы команды."""

    name: str                      # например "app.open", "window.minimize_all"
    slots: Mapping[str, Any] = field(default_factory=dict)
    confidence: float = 0.0        # 0..1
    lang: str = "ru"               # "ru" | "en"
    source_text: str = ""
    repairs: tuple[str, ...] = ()  # ASR-правки командного скелета («фал»→«файл»); не входит в to_dict

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent": self.name,
            "slots": dict(self.slots),
            "confidence": round(self.confidence, 4),
            "lang": self.lang,
            "text": self.source_text,
        }

    @staticmethod
    def from_dict(d: Mapping[str, Any]) -> "Intent":
        return Intent(
            name=str(d["intent"]),
            slots=dict(d.get("slots", {})),
            confidence=float(d.get("confidence", 0.0)),
            lang=str(d.get("lang", "ru")),
            source_text=str(d.get("text", "")),
        )


@dataclass(frozen=True)
class PlanStep:
    """Один вызов инструмента внутри плана."""

    tool: str
    args: Mapping[str, Any] = field(default_factory=dict)
    description: str = ""


@dataclass(frozen=True)
class Plan:
    steps: tuple[PlanStep, ...]
    intent: Intent | None = None


class ResultStatus(str, Enum):
    SUCCESS = "SUCCESS"
    NOT_FOUND = "NOT_FOUND"
    AMBIGUOUS = "AMBIGUOUS"
    DENIED = "DENIED"
    CANCELLED = "CANCELLED"
    UNCONFIRMED = "UNCONFIRMED"
    UNSUPPORTED = "UNSUPPORTED"
    INVALID = "INVALID"
    FAILED = "FAILED"


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    message: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)
    error_code: str | None = None  # "denied", "not_found", "invalid_args", "cancelled", ...

    @property
    def status(self) -> ResultStatus:
        if self.error_code == "cancelled":
            return ResultStatus.CANCELLED
        if self.ok:
            return ResultStatus.SUCCESS
        return {
            "not_found": ResultStatus.NOT_FOUND, "gone": ResultStatus.NOT_FOUND,
            "ambiguous": ResultStatus.AMBIGUOUS,
            "denied": ResultStatus.DENIED, "access_denied": ResultStatus.DENIED,
            "focus_denied": ResultStatus.DENIED,
            "close_not_confirmed": ResultStatus.UNCONFIRMED,
            "focus_unconfirmed": ResultStatus.UNCONFIRMED,
            "context_missing": ResultStatus.UNCONFIRMED,
            "workflow_compile_error": ResultStatus.INVALID,
            "plan_required": ResultStatus.DENIED,
            "ui_unconfirmed": ResultStatus.UNCONFIRMED,
            "agent_unconfirmed": ResultStatus.UNCONFIRMED,
            "happ_connection_unconfirmed": ResultStatus.UNCONFIRMED,
            "media_play_unconfirmed": ResultStatus.UNCONFIRMED,
            "media_open_unconfirmed": ResultStatus.UNCONFIRMED,
            "media_context_unconfirmed": ResultStatus.UNCONFIRMED,
            "browser_navigation_unconfirmed": ResultStatus.UNCONFIRMED,
            "media_queue_unavailable": ResultStatus.NOT_FOUND,
            "media_queue_end": ResultStatus.NOT_FOUND,
            "happ_profile_ambiguous": ResultStatus.AMBIGUOUS,
            "happ_window_ambiguous": ResultStatus.AMBIGUOUS,
            "happ_profile_unavailable": ResultStatus.NOT_FOUND,
            "happ_window_unavailable": ResultStatus.NOT_FOUND,
            "happ_controls_unavailable": ResultStatus.UNSUPPORTED,
            "integration_windows_required": ResultStatus.UNSUPPORTED,
            "not_supported": ResultStatus.UNSUPPORTED, "invalid_args": ResultStatus.INVALID,
        }.get(self.error_code, ResultStatus.FAILED)

    @staticmethod
    def success(message: str = "", **data: Any) -> "ToolResult":
        return ToolResult(True, message, data)

    @staticmethod
    def failure(code: str, message: str = "", **data: Any) -> "ToolResult":
        return ToolResult(False, message, data, code)
