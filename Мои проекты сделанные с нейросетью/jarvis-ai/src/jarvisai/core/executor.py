"""Исполнитель планов: валидация → проверка риска → подтверждение → вызов → журнал.

Единственная точка, через которую инструменты вызываются. Подтверждение запрашивается
через внедряемый колбэк, поэтому слой не зависит от UI и легко тестируется.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from jarvisai.core.types import Plan, PlanStep, Risk, ToolResult
from jarvisai.security.policy import Channel, channel_accepted
from jarvisai.tools.registry import ToolRegistry

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConfirmationRequest:
    tool: str
    args: Mapping[str, Any]
    risk: Risk
    description: str


# Колбэк возвращает канал, по которому пришло ПОДТВЕРЖДЕНИЕ, либо None при отказе/таймауте.
Confirmer = Callable[[ConfirmationRequest], Channel | None]
ActionLogger = Callable[[PlanStep, Risk, ToolResult], None]
# Проверка прав по тарифу: None — выполнять, иначе готовый отказ (см. entitlements.EntitlementService.gate).
Gate = Callable[[str], ToolResult | None]


class Executor:
    def __init__(self, registry: ToolRegistry, confirmer: Confirmer,
                 action_logger: ActionLogger | None = None, gate: Gate | None = None,
                 cancelled: Callable[[], bool] | None = None) -> None:
        self._registry = registry
        self._confirm = confirmer
        self._log = action_logger
        self._gate = gate
        self._cancelled = cancelled or (lambda: False)

    def run_step(self, step: PlanStep, *, requires: str | None = None) -> ToolResult:
        def check_permissions() -> ToolResult | None:
            if self._gate is None:
                return None
            parent_denial = self._gate(requires) if requires else None
            return parent_denial if parent_denial is not None else self._gate(step.tool)

        spec = self._registry.get(step.tool)
        if spec is None:
            return self._done(step, Risk.SAFE, ToolResult.failure("unknown_tool", step.tool))
        # Тарифная проверка — на уровне исполнения, до валидации и до запроса подтверждения:
        # отказанный по плану инструмент не должен ни раскрывать схему, ни тревожить пользователя.
        if self._gate is not None:
            try:
                denial = check_permissions()
            except Exception:  # сбой проверки прав = отказ (fail closed), а не пропуск
                log.exception("entitlement gate failed for %s", step.tool)
                denial = ToolResult.failure("denied", "entitlement check failed")
            if denial is not None:
                return self._done(step, spec.risk, denial)
        args, errors = self._registry.validate(step.tool, step.args)
        if errors:
            return self._done(step, spec.risk,
                              ToolResult.failure("invalid_args", "; ".join(errors)))
        risk = spec.effective_risk(args)
        if risk != Risk.SAFE:
            answer = self._confirm(ConfirmationRequest(step.tool, args, risk, step.description))
            if answer is None or not channel_accepted(risk, answer):
                return self._done(step, risk, ToolResult.failure("cancelled", "not confirmed"))
        if self._cancelled():
            return self._done(step, risk, ToolResult.failure("cancelled", "operation cancelled"))
        if self._gate is not None:
            try:
                denial = check_permissions()
            except Exception:
                log.exception("entitlement recheck failed for %s", step.tool)
                denial = ToolResult.failure("denied", "entitlement check failed")
            if denial is not None:
                return self._done(step, risk, denial)
        try:
            result = spec.handler(**args)
        except Exception as exc:  # инструмент не должен ронять ядро
            log.exception("tool %s crashed", step.tool)
            result = ToolResult.failure("tool_error", f"{type(exc).__name__}: {exc}")
        return self._done(step, risk, result)

    def run_plan(self, plan: Plan) -> list[ToolResult]:
        """Выполняет шаги по порядку; останавливается на первой ошибке."""
        results: list[ToolResult] = []
        for step in plan.steps:
            res = self.run_step(step)
            results.append(res)
            if not res.ok:
                break
        return results

    def _done(self, step: PlanStep, risk: Risk, result: ToolResult) -> ToolResult:
        if self._log is not None:
            try:
                self._log(step, risk, result)
            except Exception:  # журнал не должен ломать выполнение
                log.exception("action logger failed")
        return result
