"""Локальное хранилище лицензии.

Что хранится: сам токен (`license.token`), подписанные токены отзыва (`revocations.json`) и
служебное состояние (`state.json`: время последнего онлайн-подтверждения, максимальное виденное
время). Целостность токенов обеспечивает подпись Ed25519 — она проверяется при каждой загрузке,
поэтому подмена файла бесполезна. Конфиденциальность токена не требуется (приватного секрета в нём
нет), шифрование DPAPI на этом этапе НЕ реализовано.

Запись атомарная (временный файл + os.replace): сбой посреди записи не оставляет битый файл.
`state.json` не подписан и может быть изменён локальным пользователем; это известное ограничение
офлайн-лицензирования (см. документацию), защита от отката часов — «лучшее усилие».
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class StoredState:
    last_online_check: int | None = None
    high_water: int = 0                       # максимальное виденное время (защита от отката часов)
    revocation_tokens: list[str] = field(default_factory=list)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class LicenseStore:
    def __init__(self, directory: Path) -> None:
        self.dir = Path(directory)

    @property
    def token_path(self) -> Path:
        return self.dir / "license.token"

    @property
    def state_path(self) -> Path:
        return self.dir / "state.json"

    def read_token(self) -> str | None:
        try:
            text = self.token_path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return None
        return text or None

    def write_token(self, token: str) -> None:
        _atomic_write(self.token_path, token.strip() + "\n")

    def clear_token(self) -> None:
        try:
            self.token_path.unlink()
        except FileNotFoundError:
            pass

    def read_state(self) -> StoredState:
        try:
            d = json.loads(self.state_path.read_text(encoding="utf-8"))
            lo = d.get("last_online_check")
            hw = d.get("high_water", 0)
            revs = d.get("revocation_tokens", [])
            return StoredState(
                lo if isinstance(lo, int) and not isinstance(lo, bool) else None,
                hw if isinstance(hw, int) and not isinstance(hw, bool) and hw >= 0 else 0,
                [r for r in revs if isinstance(r, str)] if isinstance(revs, list) else [])
        except (OSError, ValueError, AttributeError):
            return StoredState()

    def write_state(self, st: StoredState) -> None:
        _atomic_write(self.state_path, json.dumps(
            {"last_online_check": st.last_online_check, "high_water": st.high_water,
             "revocation_tokens": st.revocation_tokens}, indent=2))
