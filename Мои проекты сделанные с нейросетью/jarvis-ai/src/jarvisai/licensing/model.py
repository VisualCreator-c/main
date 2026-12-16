"""Модель лицензии: состояния, полезная нагрузка, итоговый статус.

Все времена — целые секунды UNIX (UTC). Часы внедряются, поэтому логика детерминированно
тестируется без `sleep` и без зависимости от текущей даты.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

from jarvisai.licensing.tiers import Tier

DAY = 86_400
SUPPORTED_VERSION = 1
PAID_PLANS = (Tier.PRO, Tier.MAX)


class LicenseState(str, Enum):
    FREE = "free"                    # лицензии нет — полноценный бесплатный режим
    ACTIVE = "active"
    TRIAL = "trial"
    EXPIRED = "expired"              # срок и льготный период вышли → план FREE
    CANCELLED = "cancelled"          # подписка отменена, оплаченный период ещё идёт
    PAST_DUE = "past_due"            # платёж просрочен, доступ сохраняется до конца периода/льготы
    REVOKED = "revoked"              # отозвана издателем → план FREE
    GRACE_PERIOD = "grace_period"    # срок вышел, действует льготный период
    OFFLINE_VALID = "offline_valid"  # подпись и срок верны, но подтверждение «онлайн» давно не было


class LicenseError(Exception):
    """Ошибка разбора/проверки токена. `code` стабилен и пригоден для UI и тестов."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


_STATUSES = ("active", "trial", "cancelled", "past_due")


@dataclass(frozen=True)
class LicensePayload:
    license_id: str
    plan: Tier
    status: str                       # active | trial | cancelled | past_due (на момент выпуска)
    issued_at: int
    expires_at: int                   # конец оплаченного периода
    kid: str
    seq: int = 1                      # растёт при продлении/смене плана; защита от отката на старый токен
    starts_at: int = 0
    grace_days: int = 7
    device_id: str | None = None      # привязка к машине (хэш), если задана
    issuer: str = "jarvisai"
    recheck_after_days: int | None = None   # через сколько дней без онлайн-подтверждения → OFFLINE_VALID
    offline_max_days: int | None = None     # максимум дней без подтверждения; потом льготный период
    typ: str = "license"
    ver: int = SUPPORTED_VERSION

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "typ": self.typ, "ver": self.ver, "license_id": self.license_id, "plan": self.plan.value,
            "status": self.status, "issued_at": self.issued_at, "expires_at": self.expires_at,
            "kid": self.kid, "seq": self.seq, "starts_at": self.starts_at, "grace_days": self.grace_days,
            "issuer": self.issuer,
        }
        for k in ("device_id", "recheck_after_days", "offline_max_days"):
            v = getattr(self, k)
            if v is not None:
                d[k] = v
        return d

    @staticmethod
    def from_dict(d: Mapping[str, Any]) -> "LicensePayload":
        def need(key: str, kind: type | tuple[type, ...]) -> Any:
            v = d.get(key)
            if isinstance(v, bool) or not isinstance(v, kind):
                raise LicenseError("malformed", f"bad or missing field: {key}")
            return v

        if d.get("typ") != "license":
            raise LicenseError("wrong_type", "not a license token")
        if need("ver", int) != SUPPORTED_VERSION:
            raise LicenseError("unsupported_version", "unsupported license version")
        try:
            plan = Tier(need("plan", str))
        except ValueError:
            raise LicenseError("unsupported_plan", "unknown plan") from None
        if plan not in PAID_PLANS:
            raise LicenseError("unsupported_plan", "license must be for a paid plan")
        status = need("status", str)
        if status not in _STATUSES:
            raise LicenseError("malformed", "bad status")
        opt_int = lambda k: (need(k, int) if d.get(k) is not None else None)  # noqa: E731
        device = d.get("device_id")
        if device is not None and not isinstance(device, str):
            raise LicenseError("malformed", "bad device_id")
        p = LicensePayload(
            license_id=need("license_id", str), plan=plan, status=status,
            issued_at=need("issued_at", int), expires_at=need("expires_at", int), kid=need("kid", str),
            seq=need("seq", int), starts_at=need("starts_at", int), grace_days=need("grace_days", int),
            device_id=device, issuer=need("issuer", str), recheck_after_days=opt_int("recheck_after_days"),
            offline_max_days=opt_int("offline_max_days"))
        if not p.license_id or p.expires_at <= p.starts_at or p.grace_days < 0 or p.seq < 0:
            raise LicenseError("malformed", "inconsistent license fields")
        return p


@dataclass(frozen=True)
class RevocationPayload:
    license_id: str
    revoked_at: int
    kid: str
    reason: str = ""
    issuer: str = "jarvisai"
    typ: str = "revocation"
    ver: int = SUPPORTED_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {"typ": self.typ, "ver": self.ver, "license_id": self.license_id,
                "revoked_at": self.revoked_at, "kid": self.kid, "reason": self.reason,
                "issuer": self.issuer}

    @staticmethod
    def from_dict(d: Mapping[str, Any]) -> "RevocationPayload":
        if d.get("typ") != "revocation":
            raise LicenseError("wrong_type", "not a revocation token")
        if d.get("ver") != SUPPORTED_VERSION:
            raise LicenseError("unsupported_version", "unsupported version")
        lid, at, kid = d.get("license_id"), d.get("revoked_at"), d.get("kid")
        if not (isinstance(lid, str) and lid and isinstance(kid, str) and isinstance(at, int)
                and not isinstance(at, bool)):
            raise LicenseError("malformed", "bad revocation fields")
        return RevocationPayload(lid, at, kid, str(d.get("reason", "")), str(d.get("issuer", "jarvisai")))


@dataclass(frozen=True)
class LicenseStatus:
    """Итог оценки лицензии. `plan` — тариф, который реально действует сейчас."""

    state: LicenseState
    plan: Tier
    licensed_plan: Tier | None = None   # план в токене (может отличаться от действующего)
    license_id: str | None = None
    expires_at: int | None = None       # конец оплаченного периода
    valid_until: int | None = None      # конец доступа без льготы (с учётом offline_max_days)
    grace_until: int | None = None
    reason: str = ""                    # короткий код причины (для UI и диагностики)
    issuer: str | None = None
    is_test: bool = False               # ключ не «production» (mock/dev): это НЕ реальная покупка
    clock_adjusted: bool = False        # часы отстают от ранее виденного времени

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value, "plan": self.plan.value,
            "licensed_plan": self.licensed_plan.value if self.licensed_plan else None,
            "license_id": self.license_id, "expires_at": self.expires_at,
            "valid_until": self.valid_until, "grace_until": self.grace_until, "reason": self.reason,
            "issuer": self.issuer, "is_test": self.is_test, "clock_adjusted": self.clock_adjusted,
        }


FREE_STATUS = LicenseStatus(LicenseState.FREE, Tier.FREE)


@dataclass(frozen=True)
class ActivationResult:
    ok: bool
    code: str                  # "ok" или код ошибки
    message: str = ""
    kind: str = ""             # activated | renewed | upgraded | downgraded | replaced | cancelled | updated | unchanged
    status: LicenseStatus = field(default_factory=lambda: FREE_STATUS)
