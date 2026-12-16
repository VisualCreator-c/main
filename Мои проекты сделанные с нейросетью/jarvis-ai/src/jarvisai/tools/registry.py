"""Реестр инструментов: типизированные параметры, уровень риска, валидация аргументов.

Новый инструмент добавляется регистрацией ToolSpec — ядро переписывать не нужно.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from jarvisai.core.types import Risk, ToolResult

Handler = Callable[..., ToolResult]
RiskFn = Callable[[Mapping[str, Any]], Risk]


@dataclass(frozen=True)
class Param:
    name: str
    type: type | tuple[type, ...]
    required: bool = True
    default: Any = None
    choices: tuple[Any, ...] | None = None
    description: str = ""


@dataclass(frozen=True)
class ToolSpec:
    name: str                       # "app.open"
    description: str
    params: tuple[Param, ...]
    risk: Risk
    handler: Handler
    risk_fn: RiskFn | None = None   # динамический риск по аргументам (может только повышать)

    def effective_risk(self, args: Mapping[str, Any]) -> Risk:
        if self.risk_fn is None:
            return self.risk
        return Risk(max(self.risk, self.risk_fn(args)))


def _type_ok(value: Any, expected: type | tuple[type, ...]) -> bool:
    types = expected if isinstance(expected, tuple) else (expected,)
    for t in types:
        if t is bool:
            if isinstance(value, bool):
                return True
        elif t is int:
            if isinstance(value, int) and not isinstance(value, bool):
                return True
        elif t is float:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return True
        elif isinstance(value, t):
            return True
    return False


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"tool already registered: {spec.name}")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def validate(self, name: str, args: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """Возвращает (очищенные аргументы с default'ами, список ошибок)."""
        spec = self._tools.get(name)
        if spec is None:
            return {}, [f"unknown tool: {name}"]
        errors: list[str] = []
        clean: dict[str, Any] = {}
        known = {p.name for p in spec.params}
        for key in args:
            if key not in known:
                errors.append(f"unexpected argument: {key}")
        for p in spec.params:
            if p.name not in args:
                if p.required:
                    errors.append(f"missing argument: {p.name}")
                else:
                    clean[p.name] = p.default
                continue
            v = args[p.name]
            if not _type_ok(v, p.type):
                errors.append(f"bad type for {p.name}")
            elif p.choices is not None and v not in p.choices:
                errors.append(f"bad value for {p.name}")
            else:
                clean[p.name] = v
        return clean, errors

    def missing_required(self, name: str, args: Mapping[str, Any]) -> list[str]:
        """Для уточняющих вопросов: какие обязательные параметры не заданы."""
        spec = self._tools.get(name)
        if spec is None:
            return []
        return [p.name for p in spec.params if p.required and p.name not in args]

    def describe(self) -> list[dict[str, Any]]:
        """Компактное описание инструментов (его размер учитывается в контексте Core)."""
        out = []
        for s in (self._tools[n] for n in self.names()):
            if s.name.startswith(("ui.", "jarvis.ui.")) or s.name in {"system.time", "web.weather"}:
                # Core is a deterministic local executor, not an LLM tool caller. For
                # the context budget we advertise the UIA surface compactly; schemas
                # remain fully available in validate() and Planner.
                out.append({"name": s.name})
            else:
                out.append({"name": s.name, "description": s.description,
                            "params": [p.name for p in s.params], "risk": s.risk.name})
        return out
