"""Герметичность тестов: guard реальных побочных эффектов Windows + детерминированные fake-объекты.

Подключается из ``tests/__init__.py`` (работает и для ``unittest discover``, и для pytest).

Что блокируется (пока guard включён, см. ``jarvisai.winproc``):
  * реальные процессы через умолчательные ``default_runner()`` / ``default_popen()`` (PowerShell, Explorer, приложения);
  * ввод с клавиатуры/мыши, фокус окон, ShellExecute/startfile, открытие браузера, громкость, питание;
  * запрос реальных Known Folder API.
Нарушение не роняет приложение (код получает штатный отказ), но фиксируется в ``winproc.guard_violations()``;
``HermeticGuardTests`` проверяет, что на момент теста нарушений нет.

Реальные интеграционные тесты Windows включаются только явно: ``JARVISAI_TEST_REAL_WINDOWS=1`` на win32
(``real_windows_enabled()``); тогда guard не ставится.

Инъекция вместо глобальных патчей: тесты передают ``runner=FakeRunner(...)`` / ``popen=FakePopen()`` в границу
реализации, а ``subprocess.run``/``Popen`` не подменяются глобально.
"""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from typing import Any, Callable, Sequence

from jarvisai import winproc

REAL_WINDOWS_FLAG = "JARVISAI_TEST_REAL_WINDOWS"


def real_windows_enabled() -> bool:
    return sys.platform == "win32" and os.environ.get(REAL_WINDOWS_FLAG) == "1"


def install() -> None:
    """Ставит guard, кроме явно разрешённого запуска на реальном Windows."""
    if real_windows_enabled():
        winproc.remove_guard()
    else:
        winproc.install_guard()


@dataclass
class Raw:
    """Сырой результат runner-а (контракт winproc.ProcessRunner)."""
    returncode: int = 0
    stdout: bytes | str | None = b""
    stderr: bytes | str | None = b""


class FakeRunner:
    """Детерминированный runner. ``responses`` — Raw, исключение (будет брошено) или callable(argv) -> Raw."""

    def __init__(self, *responses: Any, default: Any = None) -> None:
        self._responses = list(responses)
        self._default = default if default is not None else Raw()
        self.calls: list[list[str]] = []
        self.timeouts: list[float] = []

    def run(self, argv: Sequence[str], *, timeout: float) -> Any:
        self.calls.append(list(argv))
        self.timeouts.append(timeout)
        item = self._responses.pop(0) if self._responses else self._default
        if callable(item):
            item = item(list(argv))
        if isinstance(item, BaseException):
            raise item
        return item


class FakePopen:
    """Записывает запуски вместо реальных процессов; ``popen=FakePopen()`` внедряется как callable."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.waited: list[float | None] = []
        self.error = error

    def __call__(self, argv: Any, **kwargs: Any) -> "FakePopen":
        if self.error is not None:
            raise self.error
        self.calls.append((list(argv) if not isinstance(argv, str) else [argv], kwargs))
        return self

    def wait(self, timeout: float | None = None) -> int:
        self.waited.append(timeout)
        return 0

    @property
    def argvs(self) -> list[list[str]]:
        return [c[0] for c in self.calls]


class expect_violations:
    """``with expect_violations() as seen:`` — тест намеренно упирается в guard; найденные нарушения
    возвращаются в ``seen`` и НЕ засоряют общий счётчик (его проверяет HermeticGuardTests)."""

    def __enter__(self) -> list[str]:
        self._before = winproc.guard_violations()
        self.seen: list[str] = []
        return self.seen

    def __exit__(self, *exc: object) -> None:
        now = winproc.guard_violations()
        self.seen.extend(now[len(self._before):])
        winproc.guard_reset(self._before)


def timeout_error(argv: Sequence[str] = ("x",), seconds: float = 1.0) -> subprocess.TimeoutExpired:
    return subprocess.TimeoutExpired(list(argv), seconds)


def powershell_stdout_cp866(text: str) -> bytes:
    return text.encode("cp866")


def powershell_stdout_utf8_bom(text: str) -> bytes:
    return b"\xef\xbb\xbf" + text.encode("utf-8")
