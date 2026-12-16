"""Формат токена и проверка подписи Ed25519 (публичным ключом).

    JARVIS1.<base64url(payload JSON)>.<base64url(signature)>

Подпись считается над `DOMAIN + payload_bytes` (доменное разделение), байты полезной нагрузки
берутся «как есть» — канонизация JSON не нужна. В приложении лежат только ПУБЛИЧНЫЕ ключи;
приватный ключ издателя в репозиторий и в сборку не попадает.
"""
from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from pathlib import Path

from jarvisai.settings.paths import resource_path
from typing import Any, Iterable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from jarvisai.licensing.model import LicenseError, LicensePayload, RevocationPayload

PREFIX = "JARVIS1"
DOMAIN = b"JARVISAI-LICENSE-TOKEN-V1\n"
MAX_TOKEN_CHARS = 8_192
PRODUCTION = "production"


def b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def b64u_decode(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        raise LicenseError("malformed", "bad base64") from None


@dataclass(frozen=True)
class TrustedKey:
    kid: str
    public_key: Ed25519PublicKey
    purpose: str = PRODUCTION      # "production" | "development"

    @property
    def is_test(self) -> bool:
        return self.purpose != PRODUCTION


class KeyRing:
    """Набор доверенных публичных ключей издателя (по `kid`)."""

    def __init__(self, keys: Iterable[TrustedKey] = ()) -> None:
        self._keys = {k.kid: k for k in keys}

    def get(self, kid: str) -> TrustedKey | None:
        return self._keys.get(kid)

    def kids(self) -> list[str]:
        return sorted(self._keys)

    def __len__(self) -> int:
        return len(self._keys)

    def production_only(self) -> "KeyRing":
        """Копия набора без тестовых (development) ключей."""
        return KeyRing(k for k in self._keys.values() if not k.is_test)

    @staticmethod
    def from_directory(path: Path) -> "KeyRing":
        """Читает `*.pub.json`: {"kid", "alg": "Ed25519", "public_key": base64url(raw 32 bytes),
        "purpose": "production"|"development"}. Повреждённые файлы пропускаются (ключ просто
        не станет доверенным — это безопасная сторона отказа)."""
        keys: list[TrustedKey] = []
        if path.is_dir():
            for f in sorted(path.glob("*.pub.json")):
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                    if d.get("alg") != "Ed25519":
                        continue
                    raw = b64u_decode(str(d["public_key"]))
                    keys.append(TrustedKey(str(d["kid"]), Ed25519PublicKey.from_public_bytes(raw),
                                           str(d.get("purpose", PRODUCTION))))
                except (OSError, ValueError, KeyError, LicenseError, TypeError):
                    continue
        return KeyRing(keys)


def _build_is_development() -> bool:
    """Fail-closed: только литерал `development` в build_flags включает dev-ключи."""
    from jarvisai import build_flags
    return getattr(build_flags, "BUILD_CHANNEL", PRODUCTION) == "development"


def default_keyring(*, development_build: bool | None = None) -> KeyRing:
    """Ключи, поставляемые с приложением (каталог `licensing/public_keys`).

    Тестовые ключи (`purpose = "development"`) доверяются ТОЛЬКО в development-сборке
    (`build_flags.BUILD_CHANNEL`). В production-сборке они отбрасываются даже если файл ключа
    случайно попал в каталог: лицензии, подписанные dev-ключом, там не принимаются.
    Переменные окружения и файлы настроек этот выбор изменить не могут.
    """
    ring = KeyRing.from_directory(resource_path("jarvisai/licensing/public_keys"))
    dev = _build_is_development() if development_build is None else development_build
    return ring if dev else ring.production_only()


@dataclass(frozen=True)
class Verified:
    payload: LicensePayload | RevocationPayload
    key: TrustedKey


def parse_and_verify(token: str, keyring: KeyRing) -> Verified:
    """Разбирает токен и проверяет подпись. Бросает LicenseError с устойчивым кодом."""
    if not isinstance(token, str) or len(token) > MAX_TOKEN_CHARS:
        raise LicenseError("malformed", "token is not a string or is too long")
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise LicenseError("malformed", "unexpected token format")
    payload_bytes, signature = b64u_decode(parts[1]), b64u_decode(parts[2])
    try:
        data: Any = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise LicenseError("malformed", "payload is not valid JSON") from None
    if not isinstance(data, dict):
        raise LicenseError("malformed", "payload is not an object")
    kid = data.get("kid")
    key = keyring.get(kid) if isinstance(kid, str) else None
    if key is None:
        raise LicenseError("unknown_key", "signing key is not trusted")
    try:
        key.public_key.verify(signature, DOMAIN + payload_bytes)
    except InvalidSignature:
        raise LicenseError("bad_signature", "signature check failed") from None
    # Структуру разбираем только ПОСЛЕ проверки подписи.
    typ = data.get("typ")
    if typ == "license":
        return Verified(LicensePayload.from_dict(data), key)
    if typ == "revocation":
        return Verified(RevocationPayload.from_dict(data), key)
    raise LicenseError("wrong_type", "unknown token type")
