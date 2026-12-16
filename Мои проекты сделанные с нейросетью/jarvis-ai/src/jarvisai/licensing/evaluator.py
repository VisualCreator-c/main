"""Чистая функция оценки состояния лицензии: (токен, время, контекст) → LicenseStatus.

Не читает диск, часы и сеть — всё приходит аргументами. Правила:

* нет лицензии → FREE (полноценный бесплатный режим);
* отозвана → REVOKED, план FREE;
* до `valid_until`: ACTIVE / TRIAL / CANCELLED / PAST_DUE по статусу токена; активная лицензия
  без онлайн-подтверждения дольше `recheck_after_days` отображается как OFFLINE_VALID (доступ есть);
* после `valid_until` до конца льготы — GRACE_PERIOD для active/past_due; отменённая и пробная
  лицензии льготы не получают;
* дальше — EXPIRED, план FREE.
"""
from __future__ import annotations

from jarvisai.licensing.model import (DAY, FREE_STATUS, LicensePayload, LicenseState, LicenseStatus)
from jarvisai.licensing.tiers import Tier

_BASE = {"active": LicenseState.ACTIVE, "trial": LicenseState.TRIAL,
         "cancelled": LicenseState.CANCELLED, "past_due": LicenseState.PAST_DUE}


def evaluate(payload: LicensePayload | None, now: int, *, revoked: frozenset[str] = frozenset(),
             last_online_check: int | None = None, device_id: str | None = None,
             is_test: bool = False, clock_adjusted: bool = False) -> LicenseStatus:
    if payload is None:
        return LicenseStatus(LicenseState.FREE, Tier.FREE, clock_adjusted=clock_adjusted)

    def free(state: LicenseState, reason: str, **kw: object) -> LicenseStatus:
        return LicenseStatus(state, Tier.FREE, licensed_plan=payload.plan, license_id=payload.license_id,
                             expires_at=payload.expires_at, reason=reason, issuer=payload.issuer,
                             is_test=is_test, clock_adjusted=clock_adjusted, **kw)  # type: ignore[arg-type]

    if payload.license_id in revoked:
        return free(LicenseState.REVOKED, "revoked")
    if payload.device_id is not None and payload.device_id != device_id:
        return free(LicenseState.FREE, "wrong_device")
    if now < payload.starts_at:
        return free(LicenseState.FREE, "not_yet_valid")

    confirmed = last_online_check if last_online_check is not None else payload.issued_at
    valid_until = payload.expires_at
    if payload.offline_max_days is not None:
        valid_until = min(valid_until, confirmed + payload.offline_max_days * DAY)
    grace_until = valid_until + payload.grace_days * DAY

    def granted(state: LicenseState, reason: str = "") -> LicenseStatus:
        return LicenseStatus(state, payload.plan, licensed_plan=payload.plan, license_id=payload.license_id,
                             expires_at=payload.expires_at, valid_until=valid_until,
                             grace_until=grace_until, reason=reason, issuer=payload.issuer,
                             is_test=is_test, clock_adjusted=clock_adjusted)

    if now < valid_until:
        state = _BASE[payload.status]
        if (state is LicenseState.ACTIVE and payload.recheck_after_days is not None
                and now - confirmed > payload.recheck_after_days * DAY):
            return granted(LicenseState.OFFLINE_VALID, "offline_recheck_due")
        return granted(state)
    if now < grace_until and payload.status in ("active", "past_due"):
        return granted(LicenseState.GRACE_PERIOD, "period_ended")
    return free(LicenseState.EXPIRED, "expired", valid_until=valid_until, grace_until=grace_until)


__all__ = ["evaluate", "FREE_STATUS"]
