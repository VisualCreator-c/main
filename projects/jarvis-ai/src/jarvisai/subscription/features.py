"""UI-метаданные возможностей: группа, реализована ли она сейчас, нужна ли совместимая техника.

ВАЖНО: здесь НЕТ минимального плана возможности — он живёт только в
`entitlements.plans.DEFAULT_FEATURE_MIN_PLAN` (и переопределениях `PlanConfig`). Здесь записано то,
что к тарификации не относится: честный статус реализации. Возможность, которой нет в приложении,
помечена PLANNED и никогда не показывается как «доступно сейчас».

Тест `tests/test_subscription.py` следит, чтобы таблица покрывала все возможности конфигурации планов
и чтобы ни один реализованный инструмент не зависел от возможности со статусом PLANNED.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Impl(str, Enum):
    AVAILABLE = "available"     # работает в этой сборке
    PLANNED = "planned"         # запланировано, в этой сборке нет


@dataclass(frozen=True)
class FeatureMeta:
    feature_id: str
    group: str
    impl: Impl
    hardware: bool = False      # зависит от совместимого ПК (память, видеокарта); лицензия этого не гарантирует


A, P = Impl.AVAILABLE, Impl.PLANNED

# Порядок = порядок строк в таблице сравнения (внутри группы — как записано).
FEATURE_META: tuple[FeatureMeta, ...] = (
    # --- Jarvis Core и интерфейс
    FeatureMeta("core.voice", "core", A),
    FeatureMeta("ui.standard_theme", "ui", A),
    FeatureMeta("ui.custom_themes", "ui", A),
    # --- голос
    FeatureMeta("voice.standard_packages", "voice", A),
    FeatureMeta("voice.extra_packages", "voice", P),
    FeatureMeta("voice.customization", "voice", P),
    # --- локальные языковые модели (чат — Stage 6)
    FeatureMeta("llm.single_model", "llm", P, hardware=True),
    FeatureMeta("llm.multi_model", "llm", P, hardware=True),
    FeatureMeta("llm.powerful_models", "llm", P, hardware=True),
    FeatureMeta("llm.extended_context", "llm", P, hardware=True),
    FeatureMeta("llm.parallel_delegation", "llm", P, hardware=True),
    # --- автоматизация
    FeatureMeta("macros.basic", "automation", A),
    FeatureMeta("macros.advanced", "automation", A),
    FeatureMeta("automation.sequences", "automation", A),
    FeatureMeta("workflow.execute", "automation", A),
    FeatureMeta("memory.preferences", "automation", A),
    FeatureMeta("automation.scheduler", "automation", P),
    FeatureMeta("ui.advanced_automation", "automation", A),
    # --- браузер, файлы, приложения, код
    FeatureMeta("browser.basic", "browser", A),
    FeatureMeta("browser.extended", "browser", P),
    FeatureMeta("files.advanced", "browser", P),
    FeatureMeta("apps.integrations", "browser", P),
    FeatureMeta("code.sandboxed_python", "browser", P),
    # --- компьютерное зрение
    FeatureMeta("vision.basic_inspection", "vision", A),
    FeatureMeta("vision.ocr", "vision", P),
    FeatureMeta("vision.advanced", "vision", P, hardware=True),
    # --- Jarvis Advanced Agent
    FeatureMeta("agent.advanced", "agent", A, hardware=True),
    FeatureMeta("agent.planning_model", "agent", A, hardware=True),
    FeatureMeta("agent.parallel_subtasks", "agent", P, hardware=True),
    FeatureMeta("agent.verification", "agent", A),
    FeatureMeta("agent.recovery", "agent", P),
    FeatureMeta("browser.autonomous", "agent", P),
    FeatureMeta("ui.complex_interaction", "agent", A),
)

GROUP_ORDER: tuple[str, ...] = ("core", "ui", "voice", "llm", "automation", "browser", "vision", "agent")

META_BY_ID: dict[str, FeatureMeta] = {m.feature_id: m for m in FEATURE_META}

# Какие возможности показываем на карточках планов (в этом порядке). Тариф возможности НЕ задаётся
# здесь: карточка плана T показывает те из них, чей минимальный план (по конфигурации) равен T.
CARD_HIGHLIGHTS: tuple[str, ...] = (
    # FREE
    "core.voice", "voice.standard_packages", "llm.single_model", "browser.basic", "vision.basic_inspection",
    # PRO
    "llm.multi_model", "llm.powerful_models", "llm.extended_context", "voice.extra_packages",
    "macros.advanced", "ui.advanced_automation", "browser.extended", "ui.custom_themes",
    # MAX
    "agent.advanced", "agent.planning_model", "agent.parallel_subtasks", "vision.advanced",
    "ui.complex_interaction", "browser.autonomous", "agent.verification", "agent.recovery",
)


def meta_for(feature_id: str) -> FeatureMeta:
    """Метаданные возможности; неизвестная — PLANNED (fail closed: не рекламируем неизвестное)."""
    return META_BY_ID.get(feature_id) or FeatureMeta(feature_id, "core", Impl.PLANNED)
