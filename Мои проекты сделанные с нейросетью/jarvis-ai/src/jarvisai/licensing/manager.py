"""LicenseManager: активация, продление, смена плана, отзыв и текущий статус лицензии.

Единственная точка, меняющая локальное лицензионное состояние. Не знает об инструментах и UI.
Потокобезопасен (Core и UI живут в разных потоках).
"""
from __future__ import annotations

import threading
import time
from typing import Callable

from jarvisai.licensing.evaluator import evaluate
from jarvisai.licensing.model import (ActivationResult, FREE_STATUS, LicenseError, LicensePayload,
                                      LicenseState, LicenseStatus, RevocationPayload)
from jarvisai.licensing.store import LicenseStore, StoredState
from jarvisai.licensing.tiers import Tier
from jarvisai.licensing.tokens import KeyRing, TrustedKey, parse_and_verify

CLOCK_TOLERANCE_S = 300   # небольшой откат часов (синхронизация NTP, переход на летнее время) допустим


class LicenseManager:
    def __init__(self, store: LicenseStore, keyring: KeyRing, *, clock: Callable[[], float] = time.time,
                 device_id: str | None = None) -> None:
        self._store, self._keys, self._clock, self._device = store, keyring, clock, device_id
        self._lock = threading.RLock()
        self._payload: LicensePayload | None = None
        self._key: TrustedKey | None = None
        self._revoked: set[str] = set()
        self._state = store.read_state()
        self._load_error = ""
        self._reload()

    # --- загрузка -------------------------------------------------------------------------
    def _reload(self) -> None:
        self._revoked = set()
        for tok in self._state.revocation_tokens:
            try:
                v = parse_and_verify(tok, self._keys)
            except LicenseError:
                continue            # недействительный отзыв игнорируем
            if isinstance(v.payload, RevocationPayload):
                self._revoked.add(v.payload.license_id)
        self._payload, self._key, self._load_error = None, None, ""
        tok = self._store.read_token()
        if tok is None:
            return
        try:
            v = parse_and_verify(tok, self._keys)
            if not isinstance(v.payload, LicensePayload):
                raise LicenseError("wrong_type")
            self._payload, self._key = v.payload, v.key
        except LicenseError as exc:
            # Битый/неподписанный/чужой токен не даёт ничего — работаем как FREE.
            self._load_error = f"stored_license_{exc.code}"

    def _now(self) -> tuple[int, bool]:
        """Эффективное «сейчас»: не раньше ранее виденного времени и времени выпуска лицензии."""
        raw = int(self._clock())
        floor = max(self._state.high_water, self._payload.issued_at if self._payload else 0)
        if raw + CLOCK_TOLERANCE_S < floor:
            return floor, True
        return max(raw, floor), False

    def _remember_time(self, now: int) -> None:
        if now > self._state.high_water:
            self._state.high_water = now
            self._store.write_state(self._state)

    # --- статус ---------------------------------------------------------------------------
    def status(self) -> LicenseStatus:
        with self._lock:
            now, adjusted = self._now()
            st = evaluate(self._payload, now, revoked=frozenset(self._revoked),
                          last_online_check=self._state.last_online_check, device_id=self._device,
                          is_test=bool(self._key and self._key.is_test), clock_adjusted=adjusted)
            if self._load_error and self._payload is None:
                st = LicenseStatus(LicenseState.FREE, Tier.FREE, reason=self._load_error,
                                   clock_adjusted=adjusted)
            if not adjusted:
                self._remember_time(now)
            return st

    def plan(self) -> Tier:
        return self.status().plan

    # --- действия -------------------------------------------------------------------------
    def activate(self, token: str) -> ActivationResult:
        """Проверяет и сохраняет токен. Продление, смена плана и отмена — это тоже активация
        нового токена (с большим `seq`); откат на более старый токен запрещён."""
        with self._lock:
            try:
                v = parse_and_verify(token, self._keys)
                if not isinstance(v.payload, LicensePayload):
                    raise LicenseError("wrong_type", "this is not a license token")
            except LicenseError as exc:
                return ActivationResult(False, exc.code, exc.message, status=self.status())
            new, key = v.payload, v.key
            if new.license_id in self._revoked:
                return ActivationResult(False, "revoked", "license is revoked", status=self.status())
            if new.device_id is not None and new.device_id != self._device:
                return ActivationResult(False, "wrong_device", "license is bound to another device",
                                        status=self.status())
            old = self._payload
            if old is not None and old.license_id == new.license_id:
                if (new.seq, new.issued_at) < (old.seq, old.issued_at):
                    return ActivationResult(False, "stale", "an older license version cannot replace "
                                            "a newer one", status=self.status())
                if (new.seq, new.issued_at) == (old.seq, old.issued_at):
                    return ActivationResult(True, "ok", "license already active", "unchanged", self.status())
            now = max(int(self._clock()), self._state.high_water)
            probe = evaluate(new, now, last_online_check=None, device_id=self._device,
                             is_test=key.is_test)
            if probe.state in (LicenseState.EXPIRED, LicenseState.REVOKED):
                return ActivationResult(False, "expired", "license period has ended", status=self.status())
            if probe.reason == "not_yet_valid":
                return ActivationResult(False, "not_yet_valid", "license is not valid yet",
                                        status=self.status())
            kind = self._kind(old, new)
            self._store.write_token(token)
            self._payload, self._key, self._load_error = new, key, ""
            self._state.last_online_check = None   # новое подтверждение — только через record_online_check
            self._store.write_state(self._state)
            return ActivationResult(True, "ok", "license activated", kind, self.status())

    @staticmethod
    def _kind(old: LicensePayload | None, new: LicensePayload) -> str:
        if old is None:
            return "activated"
        if old.license_id == new.license_id:
            if new.plan.rank != old.plan.rank:
                return "upgraded" if new.plan.rank > old.plan.rank else "downgraded"
            if new.status == "cancelled" and old.status != "cancelled":
                return "cancelled"
            if new.expires_at > old.expires_at:
                return "renewed"
            return "updated"
        if new.plan.rank != old.plan.rank:
            return "upgraded" if new.plan.rank > old.plan.rank else "downgraded"
        return "replaced"

    def deactivate(self) -> LicenseStatus:
        """Локально удаляет лицензию (возврат к FREE). Подписку у провайдера это НЕ отменяет."""
        with self._lock:
            self._store.clear_token()
            self._payload, self._key, self._load_error = None, None, ""
            return self.status()

    def apply_revocation(self, token: str) -> ActivationResult:
        with self._lock:
            try:
                v = parse_and_verify(token, self._keys)
                if not isinstance(v.payload, RevocationPayload):
                    raise LicenseError("wrong_type", "this is not a revocation token")
            except LicenseError as exc:
                return ActivationResult(False, exc.code, exc.message, status=self.status())
            if token.strip() not in self._state.revocation_tokens:
                self._state.revocation_tokens.append(token.strip())
                self._store.write_state(self._state)
            self._revoked.add(v.payload.license_id)
            return ActivationResult(True, "ok", "revocation applied", "revoked", self.status())

    def record_online_check(self, at: int | None = None) -> None:
        """Отметка успешного подтверждения лицензии бэкендом (бэкенда пока нет — интерфейс подготовлен)."""
        with self._lock:
            self._state.last_online_check = int(self._clock()) if at is None else int(at)
            self._store.write_state(self._state)

    @property
    def current_payload(self) -> LicensePayload | None:
        return self._payload


__all__ = ["LicenseManager", "FREE_STATUS"]
