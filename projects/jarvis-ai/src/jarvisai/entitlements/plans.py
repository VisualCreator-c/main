"""Конфигурация «план → инструменты и возможности». Планы вложены: FREE ⊂ PRO ⊂ MAX.

Конфигурация хранит не списки по планам, а МИНИМАЛЬНЫЙ план для каждого инструмента и каждой
возможности (feature). Поэтому вложенность планов соблюдается по построению: нельзя дать
возможность плану FREE и забыть про PRO. Значения по умолчанию берутся из каталога инструментов
(`ToolManifest.min_plan`) и из `DEFAULT_FEATURE_MIN_PLAN`; любое из них переопределяется словарём/JSON.

Доступность по лицензии НЕ смешивается с совместимостью оборудования: владелец PRO может не иметь
железа для тяжёлой модели — это решает Local Model Manager, а не этот модуль.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from jarvisai.licensing.tiers import Tier
from jarvisai.tools.catalog import ToolCatalog

F, PRO, MAX = Tier.FREE, Tier.PRO, Tier.MAX

# Возможности (не отдельные инструменты), которые тарифицируются. Стабильные ID.
DEFAULT_FEATURE_MIN_PLAN: dict[str, Tier] = {
    # FREE — самостоятельный полезный ассистент
    "core.voice": F, "ui.standard_theme": F, "voice.standard_packages": F, "macros.basic": PRO,
    "llm.single_model": F, "browser.basic": F, "vision.basic_inspection": PRO,
    # PRO
    "llm.multi_model": F, "llm.powerful_models": F, "llm.extended_context": PRO,
    "llm.parallel_delegation": PRO, "voice.extra_packages": PRO, "voice.customization": PRO,
    "ui.advanced_automation": PRO, "vision.ocr": PRO, "browser.extended": PRO,
    "automation.sequences": PRO, "automation.scheduler": PRO, "macros.advanced": PRO,
    "files.advanced": PRO, "code.sandboxed_python": PRO, "apps.integrations": PRO,
    "ui.custom_themes": PRO, "memory.preferences": PRO, "workflow.execute": PRO,
    # MAX
    "agent.advanced": MAX, "agent.planning_model": MAX, "agent.parallel_subtasks": MAX,
    "agent.recovery": MAX, "agent.verification": MAX, "vision.advanced": MAX,
    "browser.autonomous": MAX, "ui.complex_interaction": MAX,
}


class PlanConfigError(ValueError):
    pass


def _plan(value: Any, what: str) -> Tier:
    try:
        return Tier(str(value).lower())
    except ValueError:
        raise PlanConfigError(f"{what}: неизвестный план {value!r}") from None


@dataclass(frozen=True)
class PlanConfig:
    tool_min_plan: Mapping[str, Tier] = field(default_factory=dict)      # переопределения
    feature_min_plan: Mapping[str, Tier] = field(default_factory=dict)   # переопределения

    @staticmethod
    def from_dict(data: Mapping[str, Any], catalog: ToolCatalog) -> "PlanConfig":
        """{"tools": {"web.fetch_page": "free"}, "features": {"vision.ocr": "max"}}.
        Неизвестные инструменты/возможности — ошибка: опечатка не должна молча «открыть» доступ."""
        if not isinstance(data, Mapping):
            raise PlanConfigError("конфигурация должна быть объектом")
        unknown_keys = set(data) - {"tools", "features"}
        if unknown_keys:
            raise PlanConfigError(f"неизвестные разделы: {sorted(unknown_keys)}")
        tools: dict[str, Tier] = {}
        for name, plan in (data.get("tools") or {}).items():
            cid = catalog.resolve(name)
            if cid is None:
                raise PlanConfigError(f"неизвестный инструмент: {name}")
            tools[cid] = _plan(plan, name)
        feats: dict[str, Tier] = {}
        for name, plan in (data.get("features") or {}).items():
            if name not in DEFAULT_FEATURE_MIN_PLAN:
                raise PlanConfigError(f"неизвестная возможность: {name}")
            feats[name] = _plan(plan, name)
        return PlanConfig(tools, feats)

    @staticmethod
    def from_json_file(path: Path, catalog: ToolCatalog) -> "PlanConfig":
        try:
            return PlanConfig.from_dict(json.loads(Path(path).read_text(encoding="utf-8")), catalog)
        except (OSError, ValueError) as exc:
            if isinstance(exc, PlanConfigError):
                raise
            raise PlanConfigError(f"не удалось прочитать конфигурацию: {exc}") from exc
