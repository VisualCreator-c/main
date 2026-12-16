"""Инструмент издателя лицензий (офлайн). Приватный ключ хранится ВНЕ репозитория и ВНЕ сборки.

  python scripts/license_tool.py keygen --kid prod-2026 --out <каталог_вне_репозитория> [--purpose production|development]
  python scripts/license_tool.py issue --key <private.pem> --kid prod-2026 --plan pro --days 30 --id L-123 [--status active]
  python scripts/license_tool.py issue-dev --key <dev-private.pem> --plan pro|max [--id DEV-PRO-1] [--days 36500]
      # ТОЛЬКО development-сборка: отказ, если BUILD_CHANNEL = production; ключ обязан быть development-ключом
  python scripts/license_tool.py revoke --key <private.pem> --kid prod-2026 --id L-123
  python scripts/license_tool.py inspect <token>      # показывает поля БЕЗ проверки подписи

Файл `<kid>.pub.json` из keygen копируется в src/jarvisai/licensing/public_keys/.
"""
from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cryptography.hazmat.primitives import serialization  # noqa: E402

from jarvisai.licensing.issuer import LicenseIssuer, generate_keypair, public_key_file  # noqa: E402
from jarvisai.licensing.tiers import Tier  # noqa: E402


def _load(path: str):
    return serialization.load_pem_private_key(Path(path).read_bytes(), password=None)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen"); k.add_argument("--kid", required=True); k.add_argument("--out", required=True)
    k.add_argument("--purpose", default="production", choices=["production", "development"])
    i = sub.add_parser("issue"); i.add_argument("--key", required=True); i.add_argument("--kid", required=True)
    i.add_argument("--plan", required=True, choices=["pro", "max"]); i.add_argument("--days", type=int, required=True)
    i.add_argument("--id", required=True); i.add_argument("--status", default="active")
    i.add_argument("--device", default=None)
    d = sub.add_parser("issue-dev"); d.add_argument("--key", required=True)
    d.add_argument("--plan", required=True, choices=["pro", "max"]); d.add_argument("--id", default=None)
    d.add_argument("--days", type=int, default=None)
    r = sub.add_parser("revoke"); r.add_argument("--key", required=True); r.add_argument("--kid", required=True)
    r.add_argument("--id", required=True); r.add_argument("--reason", default="")
    n = sub.add_parser("inspect"); n.add_argument("token")
    a = ap.parse_args(argv)

    if a.cmd == "keygen":
        out = Path(a.out)
        repo = Path(__file__).resolve().parents[1]
        if repo in (out.resolve(), *out.resolve().parents):
            print("Отказ: приватный ключ нельзя создавать внутри репозитория.", file=sys.stderr)
            return 2
        out.mkdir(parents=True, exist_ok=True)
        priv, pub = generate_keypair()
        (out / f"{a.kid}.private.pem").write_bytes(priv.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        (out / f"{a.kid}.pub.json").write_text(public_key_file(a.kid, pub, a.purpose), encoding="utf-8")
        print(f"Готово: {out}. Храните *.private.pem в безопасном месте; *.pub.json — в licensing/public_keys/.")
        return 0
    if a.cmd == "issue":
        tok = LicenseIssuer(_load(a.key), a.kid).issue(license_id=a.id, plan=Tier(a.plan), issued_at=int(time.time()),
                                                       duration_days=a.days, status=a.status, device_id=a.device)
        print(tok)
        return 0
    if a.cmd == "issue-dev":
        from jarvisai.licensing.dev_issuer import (DEV_DEFAULT_DAYS, DevIssuanceDisabled, DevIssuanceError,
                                                   issue_dev_license)
        try:
            print(issue_dev_license(a.key, plan=Tier(a.plan), license_id=a.id,
                                    days=DEV_DEFAULT_DAYS if a.days is None else a.days))
        except (DevIssuanceDisabled, DevIssuanceError) as exc:
            print(f"Отказ: {exc}", file=sys.stderr)
            return 2
        return 0
    if a.cmd == "revoke":
        print(LicenseIssuer(_load(a.key), a.kid).revoke(a.id, int(time.time()), a.reason))
        return 0
    part = a.token.split(".")[1]
    print(json.dumps(json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
