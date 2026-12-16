"""Единая граница процессов Windows: запуск, захват вывода, декодирование, защита от побочных эффектов в тестах.

Контракт runner (``ProcessRunner``)
-----------------------------------
``runner.run(argv, *, timeout) -> RawResult`` где ``RawResult`` — любой объект с атрибутами
``returncode`` (int), ``stdout`` и ``stderr`` (``bytes`` | ``str`` | ``None``).
Runner МОЖЕТ бросать ``OSError`` / ``subprocess.SubprocessError`` (в т.ч. ``TimeoutExpired``);
``run_captured`` превращает любые такие исключения в ``ProcResult`` — наружу они не уходят.
Runner не использует shell: ``argv`` — список, пользовательский текст в него не подставляется.

Стратегия кодировок
-------------------
* Реальный runner работает в байтовом режиме (``text=False``): кодировку консоли Windows
  (OEM cp866 / ANSI cp1251) мы не угадываем заранее.
* Скрипты PowerShell запускаются через ``run_powershell``: перед скриптом выставляется
  ``[Console]::OutputEncoding = UTF-8``, поэтому штатный вывод — UTF-8.
* ``decode_output`` декодирует детерминированно: BOM (UTF-8/UTF-16) → строгий UTF-8 →
  кодовые страницы-кандидаты (ANSI, OEM, cp1251, cp866) в строгом режиме → UTF-8 с U+FFFD.
  Символы не пропадают молча: непереводимый байт становится видимым U+FFFD.
  Ограничение: cp1251 и cp866 различить по байтам нельзя; побеждает первая подходящая из списка.

Защита тестов (``hermetic guard``)
----------------------------------
``tests/hermetic.py`` ставит guard через ``install_guard``. Пока guard включён, умолчательные
production-границы (``default_runner``, ``default_popen``, ``desktop_allowed``) не выполняют реальных
действий: запись попадает в ``guard_violations()``, а вызывающий код получает штатный отказ (``OSError``/``False``).
Тест, которому нужен реальный Windows, включается только явно: ``JARVISAI_TEST_REAL_WINDOWS=1`` на win32.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Protocol, Sequence

__all__ = [
    "ProcResult", "ProcessRunner", "RealRunner", "HermeticViolation", "default_runner", "default_popen",
    "real_popen", "decode_output", "decode_output_ex", "run_captured", "run_powershell", "find_powershell",
    "parse_json_rows", "desktop_allowed", "install_guard", "remove_guard", "guard_active", "guard_violations",
    "guard_reset",
    "PS_UTF8_PREFIX",
]

PS_UTF8_PREFIX = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
                  "$OutputEncoding = [System.Text.Encoding]::UTF8; ")


# --------------------------------------------------------------------------- результат и контракт
@dataclass(frozen=True)
class ProcResult:
    """Нормализованный результат: строки никогда не ``None``; ``returncode`` = -1, если процесс не отработал."""

    returncode: int = -1
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    error: str | None = None            # "OSError: ..." — процесс не запустился/упал на уровне ОС
    encoding: str = "utf-8"             # кодировка, которой разобран stdout
    lossy: bool = False                 # True — при декодировании пришлось подставить U+FFFD

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and self.error is None


class ProcessRunner(Protocol):
    def run(self, argv: Sequence[str], *, timeout: float) -> Any: ...


class HermeticViolation(OSError):
    """Попытка реального действия под guard тестов. Наследует OSError: production-код обрабатывает как отказ ОС."""


# --------------------------------------------------------------------------- guard
_guard: dict[str, Any] = {"on": False, "violations": []}


def install_guard() -> None:
    _guard["on"] = True


def remove_guard() -> None:
    _guard["on"] = False


def guard_active() -> bool:
    return bool(_guard["on"])


def guard_violations() -> list[str]:
    return list(_guard["violations"])


def guard_reset(to: list[str] | None = None) -> None:
    """Только для тестов: вернуть список нарушений к ``to`` (по умолчанию — очистить)."""
    _guard["violations"] = list(to or [])


def _violation(what: str) -> HermeticViolation:
    _guard["violations"].append(what)
    return HermeticViolation(f"blocked by hermetic guard: {what}")


def desktop_allowed(what: str) -> bool:
    """False, если реальные клавиатура/мышь/окна/браузер/Explorer запрещены guard-ом (запись в нарушения)."""
    if _guard["on"]:
        _guard["violations"].append(what)
        return False
    return True


# --------------------------------------------------------------------------- реальные реализации
def _no_window_flag() -> int:
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))          # читается при вызове, не при импорте


class RealRunner:
    """Production runner: ``subprocess.run`` в байтовом режиме, без shell, stdin закрыт."""

    def run(self, argv: Sequence[str], *, timeout: float) -> subprocess.CompletedProcess:
        kwargs: dict[str, Any] = {}
        flags = _no_window_flag()
        if flags:
            kwargs["creationflags"] = flags
        return subprocess.run(list(argv), capture_output=True, timeout=timeout, check=False,
                              stdin=subprocess.DEVNULL, shell=False, **kwargs)


class _GuardedRunner:
    def run(self, argv: Sequence[str], *, timeout: float) -> Any:
        raise _violation(f"runner.run({list(argv)[:1]})")


def default_runner() -> ProcessRunner:
    """Runner по умолчанию, выбирается в момент вызова (а не при импорте)."""
    return _GuardedRunner() if _guard["on"] else RealRunner()


def real_popen(argv: Any, **kwargs: Any) -> Any:
    """Production-запуск процесса. ``subprocess.Popen`` берётся в момент вызова."""
    return subprocess.Popen(argv, **kwargs)


def _guarded_popen(argv: Any, **kwargs: Any) -> Any:
    raise _violation(f"popen({argv if isinstance(argv, str) else list(argv)[:2]})")


def default_popen() -> Callable[..., Any]:
    return _guarded_popen if _guard["on"] else real_popen


# --------------------------------------------------------------------------- декодирование
def _code_pages() -> list[str]:
    """ANSI/OEM страницы системы + кириллические кандидаты; без дубликатов, порядок детерминирован."""
    out: list[str] = []
    if sys.platform == "win32":
        try:
            import ctypes
            out += [f"cp{ctypes.windll.kernel32.GetACP()}", f"cp{ctypes.windll.kernel32.GetOEMCP()}"]
        except Exception:
            pass
    out += ["cp1251", "cp866"]
    seen: set[str] = set()
    return [c for c in out if not (c in seen or seen.add(c))]


def decode_output_ex(data: bytes | bytearray | str | None,
                     fallbacks: Iterable[str] | None = None) -> tuple[str, str, bool]:
    """-> (текст, кодировка, lossy). Никогда не бросает и не возвращает ``None``."""
    if data is None:
        return "", "utf-8", False
    if isinstance(data, str):
        return data.lstrip("\ufeff"), "str", False
    raw = bytes(data)
    if not raw:
        return "", "utf-8", False
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16").lstrip("\ufeff"), "utf-16", False
        except UnicodeDecodeError:
            pass
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig"), "utf-8-sig", False
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8"), "utf-8", False
    except UnicodeDecodeError:
        pass
    for enc in (list(fallbacks) if fallbacks is not None else _code_pages()):
        try:
            return raw.decode(enc), enc, False
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8", True


def decode_output(data: bytes | bytearray | str | None, fallbacks: Iterable[str] | None = None) -> str:
    return decode_output_ex(data, fallbacks)[0]


# --------------------------------------------------------------------------- запуск и нормализация
def run_captured(runner: ProcessRunner | None, argv: Sequence[str], *, timeout: float = 10.0,
                 fallbacks: Iterable[str] | None = None) -> ProcResult:
    """Запускает ``argv`` через runner и возвращает ``ProcResult``. Исключения процесса наружу не уходят."""
    active = runner if runner is not None else default_runner()
    try:
        raw = active.run(list(argv), timeout=timeout)
    except subprocess.TimeoutExpired:
        return ProcResult(timed_out=True, error="TimeoutExpired")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return ProcResult(error=f"{type(exc).__name__}: {exc}")
    out, enc, lossy_o = decode_output_ex(getattr(raw, "stdout", None), fallbacks)
    err, _enc, lossy_e = decode_output_ex(getattr(raw, "stderr", None), fallbacks)
    code = getattr(raw, "returncode", None)
    return ProcResult(returncode=code if isinstance(code, int) else -1, stdout=out, stderr=err,
                      encoding=enc, lossy=lossy_o or lossy_e)


def find_powershell(*, which: Callable[[str], str | None] = shutil.which,
                    isfile: Callable[[str], bool] = os.path.isfile,
                    environ: dict[str, str] | None = None) -> str | None:
    """Windows PowerShell даже при неполном PATH GUI-процесса."""
    env = os.environ if environ is None else environ
    found = which("powershell.exe") or which("pwsh.exe")
    if found:
        return found
    root = env.get("SystemRoot", r"C:\Windows")
    for sub in ("System32", "Sysnative"):
        candidate = f"{root}\\{sub}\\WindowsPowerShell\\v1.0\\powershell.exe"
        if isfile(candidate):
            return candidate
    return None


def run_powershell(runner: ProcessRunner | None, script: str, *, powershell: str | None = None,
                   timeout: float = 10.0) -> ProcResult:
    """Фиксированный скрипт PowerShell с выводом в UTF-8. Пользовательский текст в ``script`` не подставляется."""
    exe = powershell or find_powershell()
    if not exe:
        return ProcResult(error="PowerShellNotFound")
    return run_captured(runner, [exe, "-NoProfile", "-NonInteractive", "-Command", PS_UTF8_PREFIX + script],
                        timeout=timeout)


def parse_json_rows(text: str | None) -> list[dict[str, Any]]:
    """JSON PowerShell (объект или массив) -> список словарей; мусор/пустота -> []."""
    if not text or not text.strip():
        return []
    try:
        payload = json.loads(text.lstrip("\ufeff"))
    except ValueError:
        return []
    if isinstance(payload, dict):
        payload = [payload]
    return [row for row in payload if isinstance(row, dict)] if isinstance(payload, list) else []
