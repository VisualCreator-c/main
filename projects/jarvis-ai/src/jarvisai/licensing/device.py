"""Идентификатор устройства для необязательной привязки лицензии.

Возвращается хэш (SHA-256 с солью продукта), а не сам идентификатор машины. На Windows читается
MachineGuid из реестра; на других ОС — /etc/machine-id. Windows-ветка в тестах этого этапа не
проверялась на реальной системе (только логика хэширования).
"""
from __future__ import annotations

import hashlib
import sys
import uuid
from pathlib import Path

_SALT = b"jarvisai-device-v1:"


def _raw_machine_id() -> str:
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography",
                                0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
                return str(winreg.QueryValueEx(k, "MachineGuid")[0])
        except OSError:
            pass
    else:
        for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                text = Path(p).read_text(encoding="ascii").strip()
                if text:
                    return text
            except OSError:
                continue
    return f"node-{uuid.getnode():012x}"


def hash_device_id(raw: str) -> str:
    return hashlib.sha256(_SALT + raw.encode("utf-8")).hexdigest()


def machine_device_id() -> str:
    return hash_device_id(_raw_machine_id())
