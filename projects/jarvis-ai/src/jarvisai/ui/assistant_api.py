"""Потокобезопасный мост голосового Core к собственному интерфейсу JarvisAI."""
from __future__ import annotations

import threading
from typing import Any, Callable

from jarvisai.core.types import ToolResult


class JarvisUIBridge:
    """Выполняет UI-действия в Qt main thread и возвращает результат Core.

    Не передаёт Qt-виджеты наружу: разрешены только whitelisted-действия,
    реализованные MainWindow.assistant_action().
    """

    def __init__(self, window: Any, post: Callable[[Callable[[], None]], None], *,
                 timeout: float = 4.0) -> None:
        self._window = window
        self._post = post
        self._timeout = max(0.5, min(float(timeout), 15.0))
        self._main_thread = threading.get_ident()

    def __call__(self, action: str, target: str = "") -> ToolResult:
        if threading.get_ident() == self._main_thread:
            try:
                return self._window.assistant_action(action, target)
            except Exception as exc:
                return ToolResult.failure("ui_bridge_error", type(exc).__name__)

        done = threading.Event()
        expired = threading.Event()
        result: list[ToolResult] = []

        def invoke() -> None:
            try:
                if expired.is_set():
                    return
                result.append(self._window.assistant_action(action, target))
            except Exception as exc:
                result.append(ToolResult.failure("ui_bridge_error", type(exc).__name__))
            finally:
                done.set()

        self._post(invoke)
        if not done.wait(self._timeout):
            expired.set()
            return ToolResult.failure("ui_timeout", "главный поток интерфейса не ответил вовремя")
        return result[0] if result else ToolResult.failure("ui_bridge_error", "пустой ответ интерфейса")
