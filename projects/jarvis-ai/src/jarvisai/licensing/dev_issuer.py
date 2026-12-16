"""Development-only issuance of local PRO/MAX test licenses.

This is NOT a commercial licensing path. It exists so a developer can sign a license for a local
development build with a *development* Ed25519 key and paste it into the Subscription page.

Safety properties (all enforced here, covered by tests/test_local_license_activation.py):

* unavailable unless ``build_flags.BUILD_CHANNEL == "development"`` (fail-closed; the environment
  and settings files cannot turn it on);
* the signing key must correspond to a trusted public key whose ``purpose`` is ``development``;
  a production key can never be used through this module;
* the private key must live OUTSIDE the project tree (it must never be shipped or committed);
* the produced token is verified with the application's real ``parse_and_verify`` before it is returned.

The module contains no key material. The application runtime never imports it.
"""
from __future__ import annotations

import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from jarvisai.licensing.issuer import LicenseIssuer
from jarvisai.licensing.model import PAID_PLANS
from jarvisai.licensing.tiers import Tier
from jarvisai.licensing.tokens import KeyRing, b64u_encode, parse_and_verify

DEV_ISSUER_NAME = "jarvisai-dev"
#: ~100 years. The license schema requires ``expires_at``; a far-future date keeps development
#: licenses from lapsing mid-test without changing the schema or the evaluator.
DEV_DEFAULT_DAYS = 36_500
#: ``issued_at`` is back-dated by a week so that a developer machine whose clock is slightly behind the
#: signing machine does not see a "clock adjusted" warning. ``starts_at`` stays 0.
DEV_BACKDATE_S = 7 * 86_400
PUBLIC_KEYS_DIR = Path(__file__).parent / "public_keys"
PROJECT_ROOT = Path(__file__).resolve().parents[3]


class DevIssuanceDisabled(RuntimeError):
    """Raised when development license issuance is attempted in a production build."""


class DevIssuanceError(ValueError):
    """Raised when the development key/inputs do not satisfy the safety rules."""


def _channel() -> str:
    from jarvisai import build_flags
    value = getattr(build_flags, "BUILD_CHANNEL", "production")
    return value if value == "development" else "production"


def dev_issuance_enabled(build_channel: str | None = None) -> bool:
    channel = _channel() if build_channel is None else build_channel
    return channel == "development"


def _is_inside(path: Path, root: Path) -> bool:
    path, root = path.resolve(), root.resolve()
    return root == path or root in path.parents


def issue_dev_license(private_key_path: str | Path, *, plan: Tier, license_id: str | None = None,
                      days: int = DEV_DEFAULT_DAYS, now: int | None = None,
                      build_channel: str | None = None, public_keys_dir: Path | None = None,
                      project_root: Path | None = None) -> str:
    """Returns a signed ``JARVIS1.…`` token for ``plan`` (PRO or MAX)."""
    if not dev_issuance_enabled(build_channel):
        raise DevIssuanceDisabled("development license issuance is disabled in production builds")
    if plan not in PAID_PLANS:
        raise DevIssuanceError("a development license must be for PRO or MAX")
    if days <= 0:
        raise DevIssuanceError("days must be positive")
    key_path = Path(private_key_path)
    if _is_inside(key_path, project_root or PROJECT_ROOT):
        raise DevIssuanceError("the private signing key must be stored outside the project tree")
    try:
        priv = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    except (OSError, ValueError, TypeError) as exc:
        raise DevIssuanceError(f"cannot read the private signing key: {exc}") from None
    if not isinstance(priv, Ed25519PrivateKey):
        raise DevIssuanceError("the signing key must be an Ed25519 private key")

    # The key must be one of the shipped *development* public keys (never a production key).
    ring = KeyRing.from_directory(public_keys_dir or PUBLIC_KEYS_DIR)
    pub_raw = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    kid = next((k for k in ring.kids()
                if (t := ring.get(k)) is not None and t.is_test
                and t.public_key.public_bytes(serialization.Encoding.Raw,
                                              serialization.PublicFormat.Raw) == pub_raw), None)
    if kid is None:
        raise DevIssuanceError("this private key does not match any trusted development public key")

    issued_at = int(time.time()) - DEV_BACKDATE_S if now is None else int(now)
    lid = license_id or f"DEV-{plan.value.upper()}-{b64u_encode(pub_raw)[:6]}-{issued_at}"
    token = LicenseIssuer(priv, kid, issuer=DEV_ISSUER_NAME).issue(
        license_id=lid, plan=plan, issued_at=issued_at, duration_days=days, status="active")
    verified = parse_and_verify(token, KeyRing([ring.get(kid)]))        # type: ignore[list-item]
    if not verified.key.is_test:
        raise DevIssuanceError("internal error: the produced token is not bound to a development key")
    return token
