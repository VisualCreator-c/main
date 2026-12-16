"""Абстракция платёжного провайдера. Провайдер ещё не выбран, поэтому интерфейс не привязан к
конкретному сервису (Stripe, YooKassa и т.п.). Реальные провайдеры обязаны:

* проверять подпись вебхуков САМИ (до разбора тела);
* выпускать лицензии через серверную часть с приватным ключом (в приложении ключа нет);
* возвращать `is_mock=False` только если платёж действительно подтверждён провайдером.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from jarvisai.licensing.tiers import Tier


class BillingError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code, self.message = code, message or code


class BillingUnavailable(BillingError):
    """Провайдер оплаты не настроен."""


@dataclass(frozen=True)
class CheckoutSession:
    session_id: str
    plan: Tier
    provider: str
    is_mock: bool
    url: str | None            # None — настоящей страницы оплаты нет
    status: str = "pending"


@dataclass(frozen=True)
class SubscriptionInfo:
    subscription_id: str
    plan: Tier
    status: str                # active | cancelled | past_due | none
    current_period_end: int
    provider: str
    is_mock: bool
    cancel_at_period_end: bool = False


@dataclass(frozen=True)
class PaymentVerification:
    verified: bool
    provider: str
    is_mock: bool
    reason: str = ""


@dataclass(frozen=True)
class WebhookResult:
    handled: bool
    event_type: str = ""
    subscription_id: str | None = None
    message: str = ""
    signature_verified: bool = False


class BillingProvider(ABC):
    name: str = "abstract"
    is_mock: bool = True

    @abstractmethod
    def create_checkout_session(self, plan: Tier, customer_ref: str) -> CheckoutSession: ...

    @abstractmethod
    def get_subscription(self, subscription_id: str) -> SubscriptionInfo: ...

    @abstractmethod
    def cancel_subscription(self, subscription_id: str, at_period_end: bool = True) -> SubscriptionInfo: ...

    @abstractmethod
    def change_plan(self, subscription_id: str, new_plan: Tier) -> SubscriptionInfo: ...

    @abstractmethod
    def handle_webhook(self, body: bytes, signature_header: str | None) -> WebhookResult: ...

    @abstractmethod
    def verify_payment(self, session_id: str) -> PaymentVerification: ...

    @abstractmethod
    def issue_license(self, subscription_id: str) -> str:
        """Подписанный токен лицензии для подписки (на реальном провайдере — только на сервере)."""


class NullBillingProvider(BillingProvider):
    """Провайдер по умолчанию: оплата не подключена. Любая операция честно сообщает об этом."""

    name = "none"
    is_mock = False

    def _no(self) -> BillingUnavailable:
        return BillingUnavailable("billing_unavailable", "Платёжный провайдер не настроен")

    def create_checkout_session(self, plan, customer_ref): raise self._no()
    def get_subscription(self, subscription_id): raise self._no()
    def cancel_subscription(self, subscription_id, at_period_end=True): raise self._no()
    def change_plan(self, subscription_id, new_plan): raise self._no()
    def handle_webhook(self, body, signature_header): raise self._no()
    def verify_payment(self, session_id): raise self._no()
    def issue_license(self, subscription_id): raise self._no()
