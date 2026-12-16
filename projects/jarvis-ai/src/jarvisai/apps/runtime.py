"""Процессные одиночки каталога и лаунчера (ленивая инициализация)."""
from __future__ import annotations

import threading

from jarvisai.apps.catalog import AppCatalog
from jarvisai.apps.launcher import AppLauncher

_lock = threading.RLock()
_catalog: AppCatalog | None = None
_launcher: AppLauncher | None = None


def default_app_catalog() -> AppCatalog:
    global _catalog
    with _lock:
        if _catalog is None:
            cache = None
            try:
                from jarvisai.settings.paths import app_data_dir
                cache = app_data_dir() / "cache" / "app_catalog.json"
            except Exception:  # noqa: BLE001 — кэш необязателен
                pass
            _catalog = AppCatalog(cache_path=cache)
        return _catalog


def default_app_launcher() -> AppLauncher:
    global _launcher
    with _lock:
        if _launcher is None:
            _launcher = AppLauncher(default_app_catalog())
        return _launcher


def reset_for_tests() -> None:
    global _catalog, _launcher
    with _lock:
        _catalog = _launcher = None
