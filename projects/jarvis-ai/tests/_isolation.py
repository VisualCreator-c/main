"""Изоляция файловой системы и окружения для тестов Windows-границ.

``IsolatedHome`` — временный «профиль пользователя»: в нём создаются Desktop/Documents/..., а переменные
окружения (USERPROFILE, HOME, APPDATA, LOCALAPPDATA, PROGRAMDATA) указывают внутрь него, чтобы тесты
не касались реального рабочего стола, документов и AppData.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest.mock import patch


class IsolatedHome:
    def __init__(self, folders: tuple[str, ...] = ("Desktop", "Documents", "Downloads", "Pictures")) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis-home-")
        self.path = Path(self._tmp.name)
        for name in folders:
            (self.path / name).mkdir()
        self._patch = patch.dict(os.environ, {
            "USERPROFILE": str(self.path), "HOME": str(self.path), "APPDATA": str(self.path / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(self.path / "AppData" / "Local"), "PROGRAMDATA": str(self.path / "ProgramData"),
        })

    def __enter__(self) -> "IsolatedHome":
        self._patch.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._patch.stop()
        self._tmp.cleanup()
