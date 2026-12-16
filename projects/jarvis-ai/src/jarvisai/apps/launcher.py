"""Безопасный запуск приложений из каталога.

Гарантии:
  * ``shell=True`` не используется нигде; процессы запускаются списком аргументов;
  * запускается только то, что обнаружил каталог (путь к .exe / .lnk / AUMID), а не текст голосовой команды;
  * пути и AUMID валидируются (абсолютный путь, расширение, существование, нет управляющих символов/кавычек);
  * ошибки возвращаются структурно (``LaunchOutcome``), «успех» без запуска не сообщается.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Callable, Iterable

from jarvisai import winproc
from jarvisai.apps.catalog import AppCatalog
from jarvisai.apps.discovery import AppEntry, valid_aumid

log = logging.getLogger(__name__)
_BAD_PATH = re.compile(r"[\x00-\x1f\"<>|*?]")


@dataclass(frozen=True)
class LaunchOutcome:
    status: str                                   # launched | ambiguous | not_found | failed
    name: str = ""
    candidates: tuple[str, ...] = ()
    code: str = ""                                # app_removed | invalid_target | launch_failed | elevation_unsupported
    detail: str = ""
    entry: AppEntry | None = field(default=None, compare=False)


def safe_exe_path(path: str, *, isfile: Callable[[str], bool] = os.path.isfile) -> bool:
    return bool(path) and not _BAD_PATH.search(path) and path.lower().endswith(".exe") \
        and (os.path.isabs(path) or re.match(r"^[A-Za-z]:[\\/]", path) is not None) and isfile(path)


def safe_lnk_path(path: str, *, isfile: Callable[[str], bool] = os.path.isfile) -> bool:
    return bool(path) and not _BAD_PATH.search(path) and path.lower().endswith(".lnk") \
        and (os.path.isabs(path) or re.match(r"^[A-Za-z]:[\\/]", path) is not None) and isfile(path)


class AppLauncher:
    def __init__(self, catalog: AppCatalog, *, popen: Callable[..., object] | None = None,
                 startfile: Callable[[str], None] | None = None,
                 runas: Callable[[str], bool] | None = None,
                 isfile: Callable[[str], bool] = os.path.isfile,
                 is_windows: Callable[[], bool] = lambda: sys.platform == "win32") -> None:
        self.catalog, self._isfile, self._is_windows = catalog, isfile, is_windows
        self._popen_injected = popen          # None → реальный Popen выбирается в момент запуска (winproc.default_popen)
        self._startfile = startfile if startfile is not None else getattr(os, "startfile", None)
        self._startfile_injected = startfile is not None
        self._runas = runas

    def launch(self, query: str, extra_names: Iterable[str] = (), *, elevated: bool = False) -> LaunchOutcome:
        if not self._is_windows():
            return LaunchOutcome("failed", code="unsupported_platform", detail="not Windows")
        res = self.catalog.resolve(query, extra_names)
        if res.status == "not_found":
            return LaunchOutcome("not_found", name=query)
        if res.status == "ambiguous":
            return LaunchOutcome("ambiguous", name=query, candidates=tuple(res.names))
        entry = res.entry
        assert entry is not None
        if not self.catalog.is_present(entry):          # приложение удалено после построения каталога
            log.info("app %s no longer present, dropping from catalog", entry.name)
            self.catalog.forget(entry.app_id)
            if self.catalog.refresh():
                res = self.catalog.resolve(query, extra_names)
                if res.status == "found" and self.catalog.is_present(res.entry):
                    entry = res.entry
                elif res.status == "ambiguous":
                    return LaunchOutcome("ambiguous", name=query, candidates=tuple(res.names))
                else:
                    return LaunchOutcome("not_found", name=query, code="app_removed")
            else:
                return LaunchOutcome("not_found", name=query, code="app_removed")
        return self._start(entry, elevated=elevated)

    def _spawn(self, argv: list[str], **kwargs: object) -> object:
        popen = self._popen_injected if self._popen_injected is not None else winproc.default_popen()
        return popen(argv, **kwargs)

    def launch_entry(self, entry: AppEntry, *, elevated: bool = False) -> LaunchOutcome:
        return self._start(entry, elevated=elevated)

    def _start(self, entry: AppEntry, *, elevated: bool) -> LaunchOutcome:
        try:
            if entry.kind == "packaged":
                if elevated:
                    return LaunchOutcome("failed", entry.name, code="elevation_unsupported", entry=entry)
                if not valid_aumid(entry.aumid):
                    return LaunchOutcome("failed", entry.name, code="invalid_target", entry=entry)
                self._spawn(["explorer.exe", f"shell:AppsFolder\\{entry.aumid}"], close_fds=True)
            elif entry.kind == "exe" or (entry.kind == "shortcut" and elevated and entry.target):
                exe = entry.exe_path()
                if not safe_exe_path(exe, isfile=self._isfile):
                    return LaunchOutcome("failed", entry.name, code="invalid_target", detail=exe, entry=entry)
                if elevated:
                    runas = self._runas or _default_runas
                    if not runas(exe):
                        return LaunchOutcome("failed", entry.name, code="launch_failed", detail="elevation refused",
                                             entry=entry)
                else:
                    self._spawn([exe], cwd=os.path.dirname(exe) or None, close_fds=True)
            elif entry.kind == "shortcut":
                if elevated:
                    return LaunchOutcome("failed", entry.name, code="elevation_unsupported", entry=entry)
                if not safe_lnk_path(entry.path, isfile=self._isfile) or self._startfile is None:
                    return LaunchOutcome("failed", entry.name, code="invalid_target", detail=entry.path, entry=entry)
                if not self._startfile_injected and not winproc.desktop_allowed(f"startfile({entry.path})"):
                    raise OSError("startfile blocked by hermetic guard")
                self._startfile(entry.path)
            else:
                return LaunchOutcome("failed", entry.name, code="invalid_target", entry=entry)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            log.warning("launch of %s failed: %s", entry.name, exc)
            return LaunchOutcome("failed", entry.name, code="launch_failed", detail=f"{type(exc).__name__}: {exc}",
                                 entry=entry)
        log.info("launched %s (%s, %s)", entry.name, entry.kind, entry.source)
        return LaunchOutcome("launched", entry.name, entry=entry)


def _default_runas(exe: str) -> bool:
    from jarvisai.tools.builtin import _launch_executable          # локальный импорт: без циклов
    return _launch_executable(exe, elevated=True, working_directory=os.path.dirname(exe) or None)
