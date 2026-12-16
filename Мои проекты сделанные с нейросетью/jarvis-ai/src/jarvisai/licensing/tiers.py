"""Тарифы и лимиты. Единственное место, где записаны числа Free/Pro/Max.

Значения — решения по умолчанию из ТЗ (см. PROJECT_STATUS.md, «Неоднозначности»).
Подпись лицензии и офлайн-проверка живут в пакете `licensing` (Stage 5), доступ к
инструментам — в `entitlements`. Здесь только числовые лимиты контекста и моделей.

Лимиты Max в ТЗ не заданы: по умолчанию равны Pro (центральная настройка, меняется здесь).
Max отличается набором возможностей (Advanced Agent), а не размерами окон.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Tier(str, Enum):
    FREE = "free"
    PRO = "pro"
    MAX = "max"

    @property
    def rank(self) -> int:
        """Порядок вложенности планов: FREE < PRO < MAX (каждый включает предыдущий)."""
        return _TIER_RANK[self]

    def includes(self, other: "Tier") -> bool:
        """True, если этот план содержит всё, что есть в `other`."""
        return self.rank >= other.rank


_TIER_RANK = {Tier.FREE: 0, Tier.PRO: 1, Tier.MAX: 2}


class System(str, Enum):
    CORE = "core"   # Jarvis Core
    LLM = "llm"     # дополнительная Local LLM


@dataclass(frozen=True)
class TierLimits:
    core_context: tuple[int, ...]    # доступные варианты; первый — по умолчанию
    llm_context: tuple[int, ...]
    max_installed_llms: int | None   # None — без ограничения
    full_model_catalog: bool         # Free: только одна предустановленная модель
    context_configurable: bool       # можно ли выбирать окно в настройках


LIMITS: dict[Tier, TierLimits] = {
    Tier.FREE: TierLimits((28_000,), (32_000,), None, True, False),
    Tier.PRO: TierLimits((32_000, 48_000), (32_000, 48_000, 64_000, 98_000), None, True, True),
    # Решение по умолчанию: лимиты Max = Pro (в ТЗ не заданы). Меняется только здесь.
    Tier.MAX: TierLimits((32_000, 48_000), (32_000, 48_000, 64_000, 98_000), None, True, True),
}


def chat_context_presets(tier: Tier) -> tuple[int, ...]:
    plan = LIMITS[tier]
    return (4_000, 8_000, 16_000, *plan.llm_context) if plan.context_configurable else ()


def allowed_contexts(tier: Tier, system: System) -> tuple[int, ...]:
    lim = LIMITS[tier]
    return lim.core_context if system is System.CORE else lim.llm_context


def resolve_context(tier: Tier, system: System, requested: int | None,
                    model_max: int | None = None) -> int:
    """Выбирает фактическое окно: максимальный разрешённый вариант ≤ запрошенного
    и ≤ поддерживаемого моделью. Если запроса нет — вариант по умолчанию.
    Бросает ValueError, если подходящего значения нет."""
    options = allowed_contexts(tier, system)
    if not LIMITS[tier].context_configurable or requested is None:
        requested = options[0]
    candidates = [o for o in options if o <= requested and (model_max is None or o <= model_max)]
    if not candidates:
        raise ValueError("no allowed context size fits the request and model limits")
    return max(candidates)
