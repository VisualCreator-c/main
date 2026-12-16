"""Презентер: превращает Snapshot/карточки/строки сравнения в готовые тексты (ru/en) без Qt.

Страница Qt только раскладывает эти тексты по виджетам; благодаря этому все видимые формулировки
(в том числе «не показываем платный план без проверенной лицензии») проверяются обычными тестами.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from jarvisai.licensing.tiers import Tier
from jarvisai.subscription.features import Impl
from jarvisai.subscription.service import (Badge, BillingView, CellKind, ComparisonRow, LimitsView,
                                           PlanCardView, Snapshot)

T = Callable[[str], str]

PLAN_KEY = {Tier.FREE: "sub.plan.free", Tier.PRO: "sub.plan.pro", Tier.MAX: "sub.plan.max"}
NAME_LIMIT = 4          # сколько названий возможностей перечислять в «Доступно сейчас»


def plan_label(tier: Tier, t: T) -> str:
    return t(PLAN_KEY[tier])


def fmt_date(ts: int | None) -> str:
    """Дата в UTC (ГГГГ-ММ-ДД): однозначна для любого часового пояса и не зависит от локали ОС."""
    if ts is None:
        return "—"
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")


def feature_title(feature_id: str, t: T) -> str:
    return t(f"sub.feat.{feature_id}")


def badge_text(b: Badge, t: T) -> str:
    return t(f"sub.badge.{b.value}")


def _reason_text(reason: str, t: T) -> str:
    key = f"sub.reason.{reason}"
    text = t(key)
    return t("sub.reason.other").format(code=reason or "-") if text == key else text


def limits_lines(lim: LimitsView, t: T) -> list[tuple[str, str]]:
    """[(подпись, значение)] — реальные числа из licensing.tiers."""
    def ctx(values: tuple[int, ...]) -> str:
        if len(values) == 1:
            return t("sub.limits.fixed").format(value=f"{values[0]:,}".replace(",", " "))
        return " / ".join(f"{v:,}".replace(",", " ") for v in values)

    models = (t("sub.limits.unlimited") if lim.max_installed_llms is None else str(lim.max_installed_llms))
    catalog = t("sub.limits.catalog_full" if lim.full_model_catalog else "sub.limits.catalog_one")
    return [(t("sub.limits.core_context"), ctx(lim.core_context)),
            (t("sub.limits.llm_context"), " / ".join(f"{v:,}".replace(",", " ") for v in lim.llm_context)),
            (t("sub.limits.models"), models), (t("sub.limits.catalog"), catalog)]


def _names(ids: list[str], t: T, limit: int = NAME_LIMIT) -> str:
    if not ids:
        return t("sub.current.none")
    shown = ", ".join(feature_title(i, t) for i in ids[:limit])
    rest = len(ids) - limit
    return shown + (" " + t("sub.current.more").format(n=rest) if rest > 0 else "")


class PlanStatusText:
    """Тариф и состояние лицензии без перечня возможностей."""

    def __init__(self, snap: Snapshot, t: T) -> None:
        self.plan = plan_label(snap.plan, t)
        self.badge = badge_text(snap.badge, t)
        self.badge_kind = snap.badge
        self.activation = self._activation(snap, t)
        self.expires = self._expires(snap, t)
        self.offline = self._offline(snap, t)
        self.remaining, self.deadline = self._access(snap, t)

    @staticmethod
    def _access(s: Snapshot, t: T) -> tuple[str, str]:
        if not s.activated or s.access_seconds_left is None:
            return "", ""
        until = s.grace_until if s.offline == "grace" else s.valid_until
        if until is None:
            return "", ""
        days, rest = divmod(s.access_seconds_left, 86400)
        hours, rest = divmod(rest, 3600)
        if days:
            value = t("sub.access.days").format(days=days, hours=hours)
        elif hours:
            value = t("sub.access.hours").format(hours=hours, minutes=rest // 60)
        elif rest >= 60:
            value = t("sub.access.minutes").format(minutes=rest // 60)
        else:
            value = t("sub.access.soon")
        title = t("sub.access.grace" if s.offline == "grace" else "sub.access.remaining").format(value=value)
        date = datetime.fromtimestamp(until).strftime("%d.%m.%Y, %H:%M")
        key = ("sub.access.grace_until" if s.offline == "grace" else
               "sub.access.offline_until" if s.expires_at and until < s.expires_at else "sub.access.active_until")
        return title, t(key).format(date=date)

    @staticmethod
    def _activation(s: Snapshot, t: T) -> str:
        if s.stored_license_problem:
            return t("sub.activation.problem").format(
                reason=_reason_text(s.stored_license_problem.removeprefix("stored_license_"), t))
        if s.activated:
            return t("sub.activation.test" if s.is_test else "sub.activation.verified")
        if s.license_id is not None:        # лицензия есть, но не действует (истекла/отозвана/чужое устройство)
            return t("sub.activation.inactive").format(reason=_reason_text(s.reason, t))
        return t("sub.activation.none")

    @staticmethod
    def _expires(s: Snapshot, t: T) -> str:
        if s.expires_at is None:
            return t("sub.current.none")
        if s.activated:
            if s.offline == "grace":
                return t("sub.expires.grace").format(date=fmt_date(s.expires_at), grace=fmt_date(s.grace_until))
            return t("sub.expires.value").format(date=fmt_date(s.expires_at), days=s.days_left)
        return t("sub.expires.ended").format(date=fmt_date(s.expires_at))

    @staticmethod
    def _offline(s: Snapshot, t: T) -> str:
        if s.error:
            return t("sub.offline.na")
        if s.offline == "none":
            return t("sub.offline.none")
        if s.offline == "recheck_due":
            return t("sub.offline.recheck_due").format(date=fmt_date(s.valid_until))
        if s.offline == "grace":
            return t("sub.offline.grace").format(date=fmt_date(s.grace_until))
        return t("sub.offline.valid")


class CurrentPlanText(PlanStatusText):
    """Расширенное представление тарифа для отчётности."""

    def __init__(self, snap: Snapshot, t: T, available: list[str], planned: list[str]) -> None:
        super().__init__(snap, t)
        self.available = _names(available, t)
        self.planned = _names(planned, t) if planned else t("sub.current.none")
        self.limits = limits_lines(snap.limits, t)
        self.limits_note = t("sub.limits.llm_note")


class CardText:
    """Тексты одной карточки плана."""

    def __init__(self, card: PlanCardView, t: T) -> None:
        tier = card.tier
        self.tier = tier
        self.title = plan_label(tier, t)
        self.tagline = t(f"sub.card.{tier.value}.tagline")
        prev = {Tier.PRO: Tier.FREE, Tier.MAX: Tier.PRO}.get(tier)
        self.includes = t("sub.card.includes").format(plan=plan_label(prev, t)) if prev else ""
        self.extras: list[str] = []
        if tier is Tier.FREE:
            if card.free_tools:
                self.extras.append(t("sub.card.free.tools").format(n=card.free_tools))
            self.extras += [t("sub.card.free.noreg"), t("sub.card.free.forever")]
        self.features = [(feature_title(f.feature_id, t), f.impl is Impl.PLANNED, f.hardware)
                         for f in card.features]       # (название, в разработке, нужен подходящий ПК)
        self.limit_lines = self._limits(card.limits, t)
        self.is_current = card.is_current

    @staticmethod
    def _limits(lim: LimitsView, t: T) -> list[str]:
        rows = limits_lines(lim, t)
        return [t("sub.card.limits.core").format(value=rows[0][1]),
                t("sub.card.limits.llm").format(value=rows[1][1]),
                t("sub.card.limits.models").format(value=rows[2][1])]


def cell_text(row: ComparisonRow, tier: Tier, t: T) -> str:
    kind = row.cells[tier]
    if kind is CellKind.INCLUDED:
        return t("sub.cell.included_planned" if row.impl is Impl.PLANNED else "sub.cell.included")
    return t("sub.cell.requires_pro" if kind is CellKind.REQUIRES_PRO else "sub.cell.requires_max")


def cell_tip(row: ComparisonRow, tier: Tier, t: T) -> str:
    kind = row.cells[tier]
    if kind is CellKind.INCLUDED:
        return t("sub.tag.planned.tip") if row.impl is Impl.PLANNED else t("sub.table.tip.available")
    return t("sub.table.tip.requires").format(plan=plan_label(row.min_plan, t))


def status_text(row: ComparisonRow, t: T) -> str:
    text = t("sub.status.planned" if row.impl is Impl.PLANNED else "sub.status.available")
    return f"{text} · {t('sub.status.hardware')}" if row.hardware else text


def keys_notice(s: Snapshot) -> str:
    """Ключ строки о конфигурации публичных ключей издателя."""
    if s.keyring_size == 0:
        return "sub.lic.keys.none"
    return "sub.lic.keys.ok" if s.production_keys else "sub.lic.keys.test_only"


def binding_text(s: Snapshot, t: T) -> str:
    if s.binding.kind == "none":
        return t("sub.lic.binding.none") if s.license_id else t("sub.lic.binding.no_license")
    return t(f"sub.lic.binding.{s.binding.kind}").format(short=s.binding.device_short)


def billing_texts(b: BillingView, t: T) -> tuple[str, str]:
    """(заголовок статуса, пояснение). Покупка не имитируется ни в одном из состояний."""
    if b.code == "ready":
        return t("sub.billing.ready").format(provider=b.provider), ""
    if b.code == "mock":
        return t("sub.billing.unavailable"), t("sub.billing.mock")
    return t("sub.billing.unavailable"), t("sub.billing.unavailable.body")


def checkout_visible(b: BillingView, has_handler: bool) -> bool:
    """Кнопка оформления существует только при настоящем провайдере И подключённом обработчике."""
    return bool(b.available and has_handler)


def columns_for_width(width: int) -> int:
    """Сколько карточек планов в ряд при данной ширине страницы."""
    return 3 if width >= 1000 else 2 if width >= 700 else 1
