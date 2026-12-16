"""SubscriptionService: данные и действия страницы «Подписка» без Qt.

Принципы:
* единственный источник плана — `EntitlementService.status()` (то есть LicenseManager): платный план
  показывается, только если подпись лицензии проверена; любая ошибка → FREE;
* вторую проверку лицензий не делаем: активация/деактивация — только `LicenseManager.activate/deactivate`;
* числа лимитов — `licensing.tiers.LIMITS`, минимальный план возможности — `entitlements`;
* оплата: провайдер не выбран; `BillingProvider` только сообщает о готовности, покупок здесь нет.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from jarvisai.billing.base import BillingProvider, NullBillingProvider
from jarvisai.entitlements.plans import DEFAULT_FEATURE_MIN_PLAN
from jarvisai.entitlements.service import EntitlementService
from jarvisai.licensing.manager import LicenseManager
from jarvisai.licensing.model import DAY, ActivationResult, LicenseState, LicenseStatus
from jarvisai.licensing.tiers import LIMITS, Tier
from jarvisai.licensing.tokens import KeyRing
from jarvisai.subscription.features import (CARD_HIGHLIGHTS, FEATURE_META, GROUP_ORDER, Impl, meta_for)
from jarvisai.tools.catalog import ToolCatalog, default_catalog
from jarvisai.tools.manifest import Availability

log = logging.getLogger(__name__)

PAID = (Tier.PRO, Tier.MAX)


class Badge(str, Enum):
    """Значок статуса для UI (цвет + текст; цвет никогда не единственный носитель смысла)."""
    FREE = "free"
    ACTIVE = "active"
    TRIAL = "trial"
    TEST = "test"                # подпись проверена тестовым ключом: это НЕ настоящая покупка
    GRACE = "grace"
    PAST_DUE = "past_due"
    CANCELLED = "cancelled"
    OFFLINE = "offline"
    EXPIRED = "expired"
    REVOKED = "revoked"
    ERROR = "error"


_STATE_BADGE = {
    LicenseState.FREE: Badge.FREE, LicenseState.ACTIVE: Badge.ACTIVE, LicenseState.TRIAL: Badge.TRIAL,
    LicenseState.EXPIRED: Badge.EXPIRED, LicenseState.CANCELLED: Badge.CANCELLED,
    LicenseState.PAST_DUE: Badge.PAST_DUE, LicenseState.REVOKED: Badge.REVOKED,
    LicenseState.GRACE_PERIOD: Badge.GRACE, LicenseState.OFFLINE_VALID: Badge.OFFLINE,
}


@dataclass(frozen=True)
class LimitsView:
    core_context: tuple[int, ...]
    llm_context: tuple[int, ...]
    max_installed_llms: int | None        # None — без ограничения
    full_model_catalog: bool
    context_configurable: bool


@dataclass(frozen=True)
class Binding:
    kind: str                             # none | this_device | other_device
    device_short: str = ""                # первые символы хэша; сам хэш полностью только в диагностике


@dataclass(frozen=True)
class BillingView:
    available: bool                       # True только для настоящего (не mock) подключённого провайдера
    provider: str
    is_mock: bool
    code: str                             # unavailable | mock | ready


@dataclass(frozen=True)
class Snapshot:
    plan: Tier
    state: LicenseState
    badge: Badge
    licensed_plan: Tier | None
    activated: bool                       # платный план действует прямо сейчас (подпись проверена)
    is_test: bool
    reason: str
    expires_at: int | None
    valid_until: int | None
    grace_until: int | None
    days_left: int | None
    offline: str                          # none | valid | recheck_due | grace | n/a
    binding: Binding
    issuer: str | None
    license_id: str | None
    keyring_size: int
    production_keys: bool                 # есть ли боевой публичный ключ
    can_deactivate: bool
    stored_license_problem: str          # код проблемы сохранённой лицензии ("" — всё в порядке)
    clock_adjusted: bool
    limits: LimitsView
    billing: BillingView
    error: str = ""                       # непустое — не удалось прочитать статус (показываем FREE)
    access_seconds_left: int | None = None


@dataclass(frozen=True)
class Outcome:
    """Результат действия пользователя. `message_key` — ключ строки интерфейса."""
    ok: bool
    code: str
    kind: str = ""
    plan: Tier = Tier.FREE

    @property
    def message_key(self) -> str:
        if self.ok:
            if self.kind in PLAN_ANNOUNCING_KINDS and self.plan in PAID:
                return f"sub.ok.plan_{self.plan.value}"        # «PRO plan activated.» / «MAX plan activated.»
            return f"sub.ok.{self.kind}" if self.kind in OK_KINDS else "sub.ok.activated"
        return f"sub.err.{self.code}" if self.code in ERROR_CODES else "sub.err.unknown"


PLAN_ANNOUNCING_KINDS = ("activated", "upgraded", "downgraded", "replaced")
OK_KINDS = ("activated", "renewed", "upgraded", "downgraded", "replaced", "cancelled", "updated",
            "unchanged", "deactivated", "validated")
ERROR_CODES = ("empty", "malformed", "wrong_type", "unknown_key", "no_public_keys", "bad_signature",
               "unsupported_version", "unsupported_plan", "revoked", "wrong_device", "stale", "expired",
               "not_yet_valid", "internal", "busy")


@dataclass(frozen=True)
class FeatureLine:
    feature_id: str
    impl: Impl
    hardware: bool


@dataclass(frozen=True)
class PlanCardView:
    tier: Tier
    is_current: bool
    features: tuple[FeatureLine, ...]     # то, что план добавляет (по конфигурации планов)
    limits: LimitsView
    free_tools: int | None                # для FREE: число реализованных бесплатных инструментов


class CellKind(str, Enum):
    INCLUDED = "included"
    REQUIRES_PRO = "requires_pro"
    REQUIRES_MAX = "requires_max"


@dataclass(frozen=True)
class ComparisonRow:
    feature_id: str
    group: str
    min_plan: Tier
    impl: Impl
    hardware: bool
    cells: dict[Tier, CellKind] = field(default_factory=dict)


def _limits_view(tier: Tier) -> LimitsView:
    lim = LIMITS[tier]
    return LimitsView(lim.core_context, lim.llm_context, lim.max_installed_llms, lim.full_model_catalog,
                      lim.context_configurable)


def _free_snapshot(error: str, keyring_size: int, billing: BillingView) -> Snapshot:
    return Snapshot(
        plan=Tier.FREE, state=LicenseState.FREE, badge=Badge.ERROR, licensed_plan=None, activated=False,
        is_test=False, reason="status_error", expires_at=None, valid_until=None, grace_until=None,
        days_left=None, offline="n/a", binding=Binding("none"), issuer=None, license_id=None,
        keyring_size=keyring_size, production_keys=False, can_deactivate=False, stored_license_problem="",
        clock_adjusted=False, limits=_limits_view(Tier.FREE), billing=billing, error=error)


class SubscriptionService:
    def __init__(self, manager: LicenseManager, entitlements: EntitlementService, keyring: KeyRing, *,
                 billing: BillingProvider | None = None, device_id: str | None = None,
                 clock: Callable[[], float] = time.time, catalog: ToolCatalog | None = None) -> None:
        self._manager, self._ent, self._keys = manager, entitlements, keyring
        self._billing = billing or NullBillingProvider()
        self._device = device_id
        self._clock = clock
        self._catalog = catalog or default_catalog()

    @property
    def entitlements(self) -> EntitlementService:
        """The same entitlement engine used by the subscription page and Jarvis Core."""
        return self._ent

    # --- фабрика для предпросмотра/демо ----------------------------------------------------
    @staticmethod
    def for_preview() -> "SubscriptionService":
        """Сервис без доступа к данным пользователя: временный пустой каталог, пустой набор ключей.
        Всегда FREE. Используется, когда окно создано без реального LicenseManager (демо, снимки, тесты)."""
        import shutil
        import tempfile
        import weakref
        from pathlib import Path

        from jarvisai.licensing.store import LicenseStore

        tmp = tempfile.mkdtemp(prefix="jarvisai-sub-preview-")
        keyring = KeyRing()
        manager = LicenseManager(LicenseStore(Path(tmp)), keyring, device_id=None)
        svc = SubscriptionService(manager, EntitlementService(default_catalog(), manager), keyring)
        weakref.finalize(svc, shutil.rmtree, tmp, True)      # временный каталог исчезает вместе с сервисом
        return svc

    # --- billing --------------------------------------------------------------------------
    def billing_view(self) -> BillingView:
        b = self._billing
        real = (not b.is_mock) and b.name not in ("none", "abstract", "")
        code = "ready" if real else ("mock" if b.is_mock else "unavailable")
        return BillingView(real, b.name, b.is_mock, code)

    # --- снимок состояния -----------------------------------------------------------------
    def snapshot(self) -> Snapshot:
        billing = self.billing_view()
        try:
            return self._snapshot(billing)
        except Exception as exc:                      # noqa: BLE001 — UI не должен падать из-за лицензий
            log.exception("subscription snapshot failed")
            return _free_snapshot(f"{type(exc).__name__}: {exc}", len(self._keys), billing)

    def _snapshot(self, billing: BillingView) -> Snapshot:
        st: LicenseStatus = self._ent.status()
        payload = self._manager.current_payload
        now = int(self._clock())
        granted = st.plan in PAID
        is_test = bool(st.is_test and granted)
        days_left = None
        if granted and st.expires_at is not None:
            days_left = max(0, -(-(st.expires_at - now) // DAY))
        badge = _STATE_BADGE.get(st.state, Badge.FREE)
        if granted and is_test and st.state in (LicenseState.ACTIVE, LicenseState.TRIAL):
            badge = Badge.TEST
        problem = st.reason if (not granted and st.reason.startswith("stored_license_")) else ""
        if problem:
            badge = Badge.ERROR
        offline = "none"
        if granted:
            offline = {LicenseState.OFFLINE_VALID: "recheck_due",
                       LicenseState.GRACE_PERIOD: "grace"}.get(st.state, "valid")
        access_until = st.grace_until if offline == "grace" else st.valid_until
        binding = Binding("none")
        if payload is not None and payload.device_id is not None:
            short = payload.device_id[:8]
            binding = Binding("this_device" if payload.device_id == self._device else "other_device", short)
        kids = [self._keys.get(k) for k in self._keys.kids()]
        return Snapshot(
            plan=st.plan, state=st.state, badge=badge, licensed_plan=st.licensed_plan, activated=granted,
            is_test=is_test, reason=st.reason, expires_at=st.expires_at, valid_until=st.valid_until,
            grace_until=st.grace_until, days_left=days_left, offline=offline, binding=binding,
            issuer=st.issuer, license_id=st.license_id, keyring_size=len(self._keys),
            production_keys=any(k is not None and not k.is_test for k in kids),
            can_deactivate=payload is not None or bool(problem), stored_license_problem=problem,
            clock_adjusted=st.clock_adjusted, limits=_limits_view(st.plan), billing=billing,
            access_seconds_left=max(0, access_until - now) if granted and access_until is not None else None)

    # --- действия -------------------------------------------------------------------------
    def activate(self, token: str) -> Outcome:
        """Активация вставленного токена через LicenseManager (единственная проверка лицензии)."""
        text = (token or "").strip()
        if not text:
            return Outcome(False, "empty")
        try:
            res: ActivationResult = self._manager.activate(text)
        except Exception:                             # noqa: BLE001
            log.exception("license activation raised")
            return Outcome(False, "internal")
        if res.ok:
            return Outcome(True, "ok", res.kind or "activated", res.status.plan)
        code = res.code
        if code == "unknown_key" and len(self._keys) == 0:
            code = "no_public_keys"                   # нет ни одного доверенного ключа — объясняем это прямо
        return Outcome(False, code if code in ERROR_CODES else "unknown", plan=res.status.plan)

    def deactivate(self) -> Outcome:
        """Локальное удаление лицензии. Подписку у провайдера НЕ отменяет (в UI это сказано явно)."""
        try:
            st = self._manager.deactivate()
        except Exception:                             # noqa: BLE001
            log.exception("license deactivation raised")
            return Outcome(False, "internal")
        return Outcome(True, "ok", "deactivated", st.plan)

    def revalidate(self) -> Outcome:
        """Повторная локальная проверка (подпись + срок + отзыв). Сети нет — онлайн-подтверждения тоже."""
        snap = self.snapshot()
        if snap.error:
            return Outcome(False, "internal")
        return Outcome(True, "ok", "validated", snap.plan)

    # --- планы и сравнение (из централизованной конфигурации) -------------------------------
    def _min_plan(self, feature_id: str) -> Tier:
        return self._ent.feature_min_plan(feature_id) or Tier.MAX    # неизвестное считаем самым закрытым

    def feature_ids(self) -> list[str]:
        known = [m.feature_id for m in FEATURE_META if m.feature_id in DEFAULT_FEATURE_MIN_PLAN]
        extra = sorted(set(DEFAULT_FEATURE_MIN_PLAN) - set(known))
        return known + extra

    def free_tool_count(self) -> int:
        """Сколько реализованных инструментов доступно в FREE — считается по каталогу, а не пишется вручную."""
        return sum(1 for m in self._catalog.manifests()
                   if m.availability is Availability.IMPLEMENTED
                   and self._ent.tool_min_plan(m.tool_id) is Tier.FREE)

    def plan_cards(self, current: Tier | None = None) -> list[PlanCardView]:
        """Карточки FREE/PRO/MAX. `current` — действующий план из уже полученного снимка."""
        current = current if current is not None else self._safe_plan()
        cards = []
        for tier in (Tier.FREE, Tier.PRO, Tier.MAX):
            lines = []
            for fid in CARD_HIGHLIGHTS:
                if fid in DEFAULT_FEATURE_MIN_PLAN and self._min_plan(fid) is tier:
                    m = meta_for(fid)
                    lines.append(FeatureLine(fid, m.impl, m.hardware))
            cards.append(PlanCardView(tier, tier is current, tuple(lines), _limits_view(tier),
                                      self.free_tool_count() if tier is Tier.FREE else None))
        return cards

    def comparison_rows(self) -> list[ComparisonRow]:
        order = {g: i for i, g in enumerate(GROUP_ORDER)}
        ids = self.feature_ids()
        rows = []
        for idx, fid in enumerate(ids):
            m = meta_for(fid)
            need = self._min_plan(fid)
            cells = {t: (CellKind.INCLUDED if t.includes(need)
                         else CellKind.REQUIRES_PRO if need is Tier.PRO else CellKind.REQUIRES_MAX)
                     for t in (Tier.FREE, Tier.PRO, Tier.MAX)}
            rows.append((order.get(m.group, 99), idx, ComparisonRow(fid, m.group, need, m.impl, m.hardware, cells)))
        rows.sort(key=lambda r: (r[0], r[1]))
        return [r[2] for r in rows]

    def plan_features(self, plan: Tier) -> tuple[list[str], list[str]]:
        """(доступно сейчас, входит в план, но ещё не реализовано) для плана `plan`."""
        avail, planned = [], []
        for row in self.comparison_rows():
            if plan.includes(row.min_plan):
                (avail if row.impl is Impl.AVAILABLE else planned).append(row.feature_id)
        return avail, planned

    def _safe_plan(self) -> Tier:
        try:
            return self._ent.plan()
        except Exception:                             # noqa: BLE001
            return Tier.FREE

    # --- диагностика (свёрнута по умолчанию в UI) -------------------------------------------
    def diagnostics(self) -> list[tuple[str, str]]:
        snap = self.snapshot()
        payload = self._manager.current_payload
        rows: list[tuple[str, str]] = [
            ("state", snap.state.value), ("effective_plan", snap.plan.value),
            ("licensed_plan", snap.licensed_plan.value if snap.licensed_plan else "-"),
            ("reason", snap.reason or "-"), ("license_id", snap.license_id or "-"),
            ("issuer", snap.issuer or "-"), ("is_test_key", str(snap.is_test).lower()),
            ("clock_adjusted", str(snap.clock_adjusted).lower()),
            ("trusted_keys", ", ".join(f"{k}({'test' if self._keys.get(k).is_test else 'production'})"  # type: ignore[union-attr]
                                       for k in self._keys.kids()) or "-"),
            ("billing_provider", f"{snap.billing.provider} (mock={str(snap.billing.is_mock).lower()})"),
        ]
        if payload is not None:
            rows += [("kid", payload.kid), ("seq", str(payload.seq)), ("issued_at", str(payload.issued_at)),
                     ("starts_at", str(payload.starts_at)), ("expires_at", str(payload.expires_at)),
                     ("grace_days", str(payload.grace_days)),
                     ("device_binding", (payload.device_id or "-")),
                     ("this_device", self._device or "-")]
        if snap.error:
            rows.append(("error", snap.error))
        return rows
