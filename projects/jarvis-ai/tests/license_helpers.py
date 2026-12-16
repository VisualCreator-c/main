"""Общие помощники тестов лицензирования: тестовые ключи, фиктивные часы, временное хранилище."""
from __future__ import annotations

import tempfile
from pathlib import Path

from jarvisai.licensing.issuer import LicenseIssuer, generate_keypair
from jarvisai.licensing.manager import LicenseManager
from jarvisai.licensing.model import DAY
from jarvisai.licensing.store import LicenseStore
from jarvisai.licensing.tokens import KeyRing, TrustedKey
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from jarvisai.licensing.tokens import b64u_decode

T0 = 1_800_000_000   # произвольная фиксированная «сейчас» (≈ начало 2027)


class Clock:
    def __init__(self, now: int = T0) -> None:
        self.now = now

    def __call__(self) -> float:
        return float(self.now)

    def advance(self, seconds: int = 0, days: int = 0) -> None:
        self.now += seconds + days * DAY


def make_issuer(kid: str = "test-key", purpose: str = "development", issuer: str = "jarvisai"):
    priv, pub_b64 = generate_keypair()
    key = TrustedKey(kid, Ed25519PublicKey.from_public_bytes(b64u_decode(pub_b64)), purpose)
    return LicenseIssuer(priv, kid, issuer), key


class Env:
    """Менеджер лицензий во временном каталоге с управляемыми часами."""

    def __init__(self, purpose: str = "development", device_id: str | None = "dev-1") -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.clock = Clock()
        self.issuer, self.key = make_issuer(purpose=purpose)
        self.keyring = KeyRing([self.key])
        self.device_id = device_id
        self.manager = self.new_manager()

    def new_manager(self) -> LicenseManager:
        return LicenseManager(LicenseStore(self.dir), self.keyring, clock=self.clock, device_id=self.device_id)

    def close(self) -> None:
        self._tmp.cleanup()
