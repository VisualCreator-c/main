"""Манифест инструмента: метаданные, которые не зависят от реализации.

Манифест отвечает на вопросы «что это за инструмент, какие права ему нужны, с какого плана он
доступен, как долго может выполняться и насколько он опасен». Исполняемую часть (handler,
параметры, динамический риск) по-прежнему хранит `ToolSpec` в `ToolRegistry`: для уже
реализованных инструментов входная схема выводится из `ToolSpec.params`, поэтому два описания
не могут разойтись. Для запланированных инструментов схема задаётся в манифесте явно.

Лицензирование здесь намеренно отсутствует: манифест хранит только `min_plan` как данные.
Решение «пустить / не пустить» принимает `entitlements.EntitlementService` на уровне
`Executor`, а не сами инструменты.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

from jarvisai.licensing.tiers import Tier


class Availability(str, Enum):
    IMPLEMENTED = "implemented"   # есть handler в реестре, покрыт тестами
    PLANNED = "planned"           # контракт описан, реализации ещё нет — выполнить нельзя
    PLATFORM = "platform_limited"  # реализован, но работает только на части платформ/оборудования


class RiskClass(str, Enum):
    """Классификация риска из ТЗ. Не заменяет `core.types.Risk` (политику подтверждений):
    `Risk` отвечает на вопрос «спрашивать ли пользователя», `RiskClass` — «насколько опасно»."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Permission(str, Enum):
    SYSTEM_READ = "system.read"
    SYSTEM_CONTROL = "system.control"
    APP_LAUNCH = "app.launch"
    PROCESS_CONTROL = "process.control"
    WINDOW_CONTROL = "window.control"
    INPUT_SYNTHESIS = "input.synthesis"
    SCREEN_READ = "screen.read"
    CLIPBOARD = "clipboard"
    NETWORK = "network"
    BROWSER = "browser"
    FILES_READ = "files.read"
    FILES_WRITE = "files.write"
    CODE_EXEC = "code.exec"
    LLM_DELEGATE = "llm.delegate"
    POWER = "power"
    SELF_UI = "jarvis.ui"
    AGENT = "agent"


@dataclass(frozen=True)
class ErrorRules:
    """Как инструмент обязан сообщать об ошибках."""

    codes: tuple[str, ...] = ("invalid_args", "tool_error", "cancelled", "denied", "plan_required")
    # Инструмент не вправе возвращать success при неудаче и обязан проверять итог действия.
    verify_result: bool = True
    retry_safe: bool = False   # можно ли автоматически повторять (MAX: recovery) без побочных эффектов


@dataclass(frozen=True)
class ToolManifest:
    tool_id: str
    display_name: str
    description: str
    permissions: tuple[Permission, ...]
    min_plan: Tier
    timeout_s: float
    risk_class: RiskClass
    availability: Availability
    # Для реализованных инструментов None — схема выводится из ToolSpec.
    input_schema: Mapping[str, Any] | None = None
    # Схема поля `data` в результате. Для старых инструментов — обобщённая (см. LEGACY_DATA_SCHEMA).
    data_schema: Mapping[str, Any] = field(default_factory=lambda: dict(LEGACY_DATA_SCHEMA))
    error_rules: ErrorRules = field(default_factory=ErrorRules)
    aliases: tuple[str, ...] = ()
    required_features: tuple[str, ...] = ()
    notes: str = ""

    @property
    def executable(self) -> bool:
        return self.availability is not Availability.PLANNED


LEGACY_DATA_SCHEMA: Mapping[str, Any] = {
    "type": "object", "additionalProperties": True,
    "description": "Обобщённая схема: контракт данных этого инструмента ещё не уточнён.",
}

# Единый конверт результата любого инструмента (см. tools/envelope.py).
ENVELOPE_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "required": ["success", "tool", "message", "data", "error"],
    "properties": {
        "success": {"type": "boolean"},
        "tool": {"type": "string"},
        "message": {"type": "string"},
        "data": {"type": "object"},
        "error": {"type": ["object", "null"],
                  "properties": {"code": {"type": "string"}, "message": {"type": "string"}}},
    },
}

_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean",
               dict: "object", list: "array", type(None): "null"}


def input_schema_from_params(params: Any) -> dict[str, Any]:
    """JSON-подобная схема из `ToolSpec.params` (Param.name/type/required/default/choices)."""
    props: dict[str, Any] = {}
    required: list[str] = []
    for p in params:
        types = p.type if isinstance(p.type, tuple) else (p.type,)
        names = [_JSON_TYPES.get(t, "string") for t in types]
        prop: dict[str, Any] = {"type": names[0] if len(names) == 1 else names}
        if p.choices is not None:
            prop["enum"] = list(p.choices)
        if not p.required and p.default is not None:
            prop["default"] = p.default
        if p.description:
            prop["description"] = p.description
        props[p.name] = prop
        if p.required:
            required.append(p.name)
    return {"type": "object", "properties": props, "required": required,
            "additionalProperties": False}
