"""Entitlement Engine: «доступно ли это действие на текущем плане?».

Решение принимается ЗДЕСЬ и применяется в `core.executor.Executor` (слой исполнения), а не внутри
инструментов и не в NLU. Для UI и отчётов есть `matrix()` и `check_*` без побочных эффектов.
Если инструмента нет в каталоге — отказ (fail closed).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from jarvisai.core.types import ToolResult
from jarvisai.entitlements.plans import DEFAULT_FEATURE_MIN_PLAN, PlanConfig
from jarvisai.licensing.model import LicenseState, LicenseStatus
from jarvisai.licensing.tiers import LIMITS, Tier, TierLimits
from jarvisai.tools.catalog import ToolCatalog

PLAN_TITLE = {Tier.FREE: "FREE", Tier.PRO: "PRO", Tier.MAX: "MAX"}


class StatusSource(Protocol):
    def status(self) -> LicenseStatus: ...


@dataclass(frozen=True)
class Decision:
    allowed: bool
    subject: str                       # канонический ID инструмента или возможности
    code: str                          # ok | plan_required | feature_required | not_in_catalog
    current_plan: Tier
    required_plan: Tier | None = None
    license_state: LicenseState = LicenseState.FREE
    message: str = ""


class EntitlementService:
    def __init__(self, catalog: ToolCatalog, source: StatusSource, config: PlanConfig | None = None) -> None:
        self._catalog, self._source = catalog, source
        self._config = config or PlanConfig()

    # --- планы ----------------------------------------------------------------------------
    def status(self) -> LicenseStatus:
        return self._source.status()

    def plan(self) -> Tier:
        return self.status().plan

    def limits(self) -> TierLimits:
        return LIMITS[self.plan()]

    def tool_min_plan(self, tool_id: str) -> Tier | None:
        cid = self._catalog.resolve(tool_id)
        if cid is None:
            return None
        return self._config.tool_min_plan.get(cid, self._catalog.get(cid).min_plan)  # type: ignore[union-attr]

    def feature_min_plan(self, feature: str) -> Tier | None:
        if feature not in DEFAULT_FEATURE_MIN_PLAN:
            return None
        return self._config.feature_min_plan.get(feature, DEFAULT_FEATURE_MIN_PLAN[feature])

    # --- решения --------------------------------------------------------------------------
    def check_feature(self, feature: str) -> Decision:
        st = self.status()
        need = self.feature_min_plan(feature)
        if need is None:
            return Decision(False, feature, "not_in_catalog", st.plan, None, st.state,
                            f"Неизвестная возможность: {feature}")
        if st.plan.includes(need):
            return Decision(True, feature, "ok", st.plan, need, st.state)
        return Decision(False, feature, "feature_required", st.plan, need, st.state,
                        f"Возможность доступна с плана {PLAN_TITLE[need]} (сейчас {PLAN_TITLE[st.plan]}).")

    def has_feature(self, feature: str) -> bool:
        return self.check_feature(feature).allowed

    def check_tool(self, tool_id: str) -> Decision:
        st = self.status()
        cid = self._catalog.resolve(tool_id)
        if cid is None:
            return Decision(False, tool_id, "not_in_catalog", st.plan, None, st.state,
                            f"Инструмент {tool_id} не описан в каталоге и заблокирован.")
        manifest = self._catalog.get(cid)
        need = self.tool_min_plan(cid)
        assert manifest is not None and need is not None
        if not st.plan.includes(need):
            return Decision(False, cid, "plan_required", st.plan, need, st.state,
                            f"«{manifest.display_name}» доступно с плана {PLAN_TITLE[need]} "
                            f"(сейчас {PLAN_TITLE[st.plan]}).")
        for feat in manifest.required_features:
            fd = self.check_feature(feat)
            if not fd.allowed:
                return Decision(False, cid, "feature_required", st.plan, fd.required_plan, st.state,
                                f"«{manifest.display_name}» требует возможность {feat}: {fd.message}")
        return Decision(True, cid, "ok", st.plan, need, st.state)

    def gate(self, tool_id: str) -> ToolResult | None:
        """Хук для Executor: None — можно выполнять, иначе готовый ToolResult с отказом."""
        d = self.check_tool(tool_id)
        if d.allowed:
            return None
        code = "plan_required" if d.code in ("plan_required", "feature_required") else "denied"
        return ToolResult.failure(code, d.message, tool=d.subject, reason=d.code,
                                  required_plan=d.required_plan.value if d.required_plan else None,
                                  current_plan=d.current_plan.value)

    # --- отчётность -----------------------------------------------------------------------
    def matrix(self) -> list[dict[str, Any]]:
        """Матрица «инструмент → минимальный план» с учётом конфигурации."""
        rows = []
        for m in self._catalog.manifests():
            rows.append({"tool_id": m.tool_id, "display_name": m.display_name,
                         "min_plan": self.tool_min_plan(m.tool_id).value,  # type: ignore[union-attr]
                         "availability": m.availability.value, "features": list(m.required_features)})
        return rows

    def locked_tools(self) -> list[str]:
        cur = self.plan()
        return [m.tool_id for m in self._catalog.manifests()
                if not cur.includes(self.tool_min_plan(m.tool_id))]  # type: ignore[arg-type]
