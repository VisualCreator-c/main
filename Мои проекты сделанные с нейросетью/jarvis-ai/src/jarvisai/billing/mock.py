"""Тестовый провайдер оплаты для разработки. НИКОГДА не означает реальную покупку.

* все результаты помечены `is_mock=True`, провайдер `mock`;
* `verify_payment` всегда возвращает verified=False (реальных денег не было);
* лицензии подписываются ТЕСТОВЫМ ключом (purpose="development"); в production-связке ключей
  такой ключ не доверенный, поэтому mock-лицензия в боевой сборке не активируется;
* вебхуки не имеют подписи, `signature_verified` всегда False.
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Callable

from jarvisai.billing.base import (BillingError, BillingProvider, CheckoutSession, PaymentVerification,
                                   SubscriptionInfo, WebhookResult)
from jarvisai.licensing.issuer import LicenseIssuer
from jarvisai.licensing.model import DAY
from jarvisai.licensing.tiers import Tier

PERIOD_DAYS = 30


class _Sub:
    def __init__(self, sid: str, plan: Tier, period_end: int, issued_at: int) -> None:
        self.sid, self.plan, self.period_end = sid, plan, period_end
        self.status, self.cancel_at_period_end = "active", False
        self.seq, self.issued_at = 1, issued_at


class MockBillingProvider(BillingProvider):
    name = "mock"
    is_mock = True

    def __init__(self, issuer: LicenseIssuer, clock: Callable[[], float] = time.time,
                 device_id: str | None = None) -> None:
        self._issuer, self._clock, self._device = issuer, clock, device_id
        self._sessions: dict[str, Tier] = {}
        self._subs: dict[str, _Sub] = {}

    def _now(self) -> int:
        return int(self._clock())

    def _info(self, s: _Sub) -> SubscriptionInfo:
        return SubscriptionInfo(s.sid, s.plan, s.status, s.period_end, self.name, True, s.cancel_at_period_end)

    def _sub(self, sid: str) -> _Sub:
        if sid not in self._subs:
            raise BillingError("not_found", f"подписка не найдена: {sid}")
        return self._subs[sid]

    def create_checkout_session(self, plan: Tier, customer_ref: str) -> CheckoutSession:
        if plan not in (Tier.PRO, Tier.MAX):
            raise BillingError("invalid_plan", "оформить можно только PRO или MAX")
        sid = f"mock_cs_{uuid.uuid4().hex[:12]}"
        self._sessions[sid] = plan
        return CheckoutSession(sid, plan, self.name, True, None, "mock_pending")

    def simulate_payment(self, session_id: str) -> str:
        """Только для разработки: «оплатить» сессию. Возвращает id подписки. Деньги не списываются."""
        if session_id not in self._sessions:
            raise BillingError("not_found", "сессия не найдена")
        sid = f"mock_sub_{uuid.uuid4().hex[:12]}"
        now = self._now()
        self._subs[sid] = _Sub(sid, self._sessions.pop(session_id), now + PERIOD_DAYS * DAY, now)
        return sid

    def get_subscription(self, subscription_id: str) -> SubscriptionInfo:
        return self._info(self._sub(subscription_id))

    def cancel_subscription(self, subscription_id: str, at_period_end: bool = True) -> SubscriptionInfo:
        s = self._sub(subscription_id)
        s.status, s.cancel_at_period_end = "cancelled", at_period_end
        s.seq += 1
        if not at_period_end:
            s.period_end = self._now()
        return self._info(s)

    def change_plan(self, subscription_id: str, new_plan: Tier) -> SubscriptionInfo:
        if new_plan not in (Tier.PRO, Tier.MAX):
            raise BillingError("invalid_plan", "смена возможна только на PRO или MAX")
        s = self._sub(subscription_id)
        if s.status == "cancelled":
            raise BillingError("cancelled", "подписка отменена")
        s.plan, s.seq = new_plan, s.seq + 1
        return self._info(s)

    def handle_webhook(self, body: bytes, signature_header: str | None) -> WebhookResult:
        try:
            ev = json.loads(body.decode("utf-8"))
            typ, sid = str(ev["type"]), str(ev["subscription_id"])
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            return WebhookResult(False, message="некорректное тело вебхука")
        s = self._subs.get(sid)
        if s is None:
            return WebhookResult(False, typ, sid, "подписка не найдена")
        if typ == "subscription.renewed":
            s.period_end += PERIOD_DAYS * DAY
            s.status, s.seq = "active", s.seq + 1
        elif typ == "payment.failed":
            s.status, s.seq = "past_due", s.seq + 1
        elif typ == "subscription.cancelled":
            self.cancel_subscription(sid)
        else:
            return WebhookResult(False, typ, sid, "неизвестный тип события")
        return WebhookResult(True, typ, sid, "обработано (mock)", signature_verified=False)

    def verify_payment(self, session_id: str) -> PaymentVerification:
        return PaymentVerification(False, self.name, True, "mock_provider_no_real_payment")

    def issue_license(self, subscription_id: str) -> str:
        s = self._sub(subscription_id)
        now = self._now()
        if s.period_end <= now:
            raise BillingError("period_ended", "оплаченный период закончился, лицензию выпустить нельзя")
        remaining_days = max(1, -(-(s.period_end - now) // DAY))
        return self._issuer.issue(
            license_id=subscription_id, plan=s.plan, issued_at=max(now, s.issued_at),
            duration_days=remaining_days, status=s.status, seq=s.seq, device_id=self._device)
