"""Каталоги данных приложения. На Windows — %APPDATA%\\JarvisAI; JARVISAI_HOME переопределяет."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def resource_path(relative: str) -> Path:
    """Read-only bundle resource, using the same layout as the build manifest."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / relative
    package = Path(__file__).resolve().parents[1]
    if relative.startswith("jarvisai/"):
        return package.parent / relative
    return installation_dir() / relative


def installation_dir() -> Path:
    """Directory containing the JarvisAI executable or source checkout."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    package = Path(__file__).resolve().parents[1]
    return package.parent.parent if package.parent.name == "src" else package


def app_data_dir() -> Path:
    override = os.environ.get("JARVISAI_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "win32" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"]) / "JarvisAI"
    else:  # разработка/тесты на не-Windows
        base = Path.home() / ".local" / "share" / "JarvisAI"
    base.mkdir(parents=True, exist_ok=True)
    return base


def settings_file() -> Path:
    return app_data_dir() / "settings.json"
