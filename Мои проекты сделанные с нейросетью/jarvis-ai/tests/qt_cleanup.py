"""Корректное освобождение окон Qt в тестах.

Без этого окна, таймеры и сигналы доживают до финализации интерпретатора, и на Windows процесс pytest
аварийно завершается ПОСЛЕ успешного прогона (access violation, «QThreadStorage: entry destroyed»).
Каждый тест закрывает свои окна, а класс в конце прогоняет очередь событий (в т.ч. отложенные удаления).
Работает и с заглушкой Qt (tests/fake_qt.py): отсутствующие методы пропускаются.
"""
from __future__ import annotations

import gc


def flush_events() -> None:
    try:
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None and hasattr(app, "processEvents"):
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
    except Exception:                         # noqa: BLE001 — заглушка Qt или нет приложения
        pass


def dispose_window(win) -> None:
    for name in ("close", "deleteLater"):
        fn = getattr(win, name, None)
        if callable(fn):
            try:
                fn()
            except Exception:                 # noqa: BLE001
                pass
    flush_events()


def final_flush() -> None:
    flush_events()
    gc.collect()
    flush_events()
