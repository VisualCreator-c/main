"""Сторона издателя: выпуск подписанных токенов.

ВАЖНО: этот модуль не содержит ключей. Приложение в рантайме его не использует; он нужен
скрипту `scripts/license_tool.py`, mock-провайдеру оплаты и тестам. Приватный ключ создаётся и
хранится вне репозитория и вне сборки.
"""
from __future__ import annotations

import json
from dataclasses import replace

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from jarvisai.licensing.model import DAY, LicensePayload, RevocationPayload
from jarvisai.licensing.tiers import Tier
from jarvisai.licensing.tokens import DOMAIN, PREFIX, b64u_encode


def generate_keypair() -> tuple[Ed25519PrivateKey, str]:
    """(приватный ключ, публичный ключ как base64url raw 32 байта)."""
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return priv, b64u_encode(pub)


def public_key_file(kid: str, public_b64: str, purpose: str = "production") -> str:
    return json.dumps({"kid": kid, "alg": "Ed25519", "public_key": public_b64, "purpose": purpose},
                      indent=2)


def _sign(priv: Ed25519PrivateKey, data: dict) -> str:
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return f"{PREFIX}.{b64u_encode(raw)}.{b64u_encode(priv.sign(DOMAIN + raw))}"


class LicenseIssuer:
    def __init__(self, private_key: Ed25519PrivateKey, kid: str, issuer: str = "jarvisai") -> None:
        self._priv, self.kid, self.issuer = private_key, kid, issuer

    def issue(self, *, license_id: str, plan: Tier, issued_at: int, duration_days: int,
              status: str = "active", seq: int = 1, grace_days: int = 7, device_id: str | None = None,
              starts_at: int = 0, recheck_after_days: int | None = None,
              offline_max_days: int | None = None) -> str:
        payload = LicensePayload(
            license_id=license_id, plan=plan, status=status, issued_at=issued_at,
            expires_at=issued_at + duration_days * DAY, kid=self.kid, seq=seq, starts_at=starts_at,
            grace_days=grace_days, device_id=device_id, issuer=self.issuer,
            recheck_after_days=recheck_after_days, offline_max_days=offline_max_days)
        return _sign(self._priv, payload.to_dict())

    def reissue(self, payload: LicensePayload, **changes: object) -> str:
        """Новый токен на основе старого (продление, смена плана, отмена): seq растёт."""
        changes.setdefault("seq", payload.seq + 1)
        return _sign(self._priv, replace(payload, kid=self.kid, issuer=self.issuer, **changes).to_dict())

    def revoke(self, license_id: str, revoked_at: int, reason: str = "") -> str:
        return _sign(self._priv, RevocationPayload(license_id, revoked_at, self.kid, reason,
                                                   self.issuer).to_dict())
