"""Обнаружение установленных приложений Windows.

Источники (все только на чтение):
  1. ярлыки меню «Пуск» текущего пользователя;
  2. ярлыки меню «Пуск» для всех пользователей;
  3. реестр App Paths (HKCU/HKLM, 64/32-бит);
  4. зарегистрированные настольные приложения (Uninstall: DisplayName + DisplayIcon/InstallLocation);
  5. пакетные приложения (Microsoft Store/MSIX) — через фиксированную константную команду Get-StartApps
     (без пользовательского ввода, без shell, с таймаутом).

Всё окружение (файловая система, реестр, PowerShell) подаётся через ``DiscoveryEnv``,
поэтому логика проверяется на любой ОС фейками. Любой недоступный ключ/битый ярлык
пропускается и попадает в ``DiscoveryReport.errors``, но не роняет обнаружение.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Protocol

from jarvisai import winproc
from jarvisai.apps.lnk import LinkInfo, parse_lnk
from jarvisai.apps.text import fold

log = logging.getLogger(__name__)

SRC_START_USER, SRC_START_COMMON = "start_menu_user", "start_menu_common"
SRC_APP_PATHS, SRC_UNINSTALL, SRC_PACKAGED = "app_paths", "registered", "packaged"
SOURCE_PRIORITY = {SRC_START_USER: 0, SRC_START_COMMON: 1, SRC_APP_PATHS: 2, SRC_UNINSTALL: 3, SRC_PACKAGED: 4}

_JUNK = re.compile(
    r"\b(uninstall|uninstaller|remove|readme|release notes|license|licence|documentation|manual|help|"
    r"website|web site|support|changelog|"
    r"удалить|удаление|деинсталл\w*|справка|документация|лицензия|сайт)\b", re.I)
_JUNK_UNINSTALL = re.compile(
    r"redistributable|runtime|\bupdate\b|hotfix|driver|c\+\+|\.net |\bsdk\b|security update", re.I)
_EXE_RE = re.compile(r"^\s*\"?([^\"]+?\.exe)\"?(?:\s*,\s*-?\d+)?\s*$", re.I)
_APPID_OK = re.compile(r"^[A-Za-z0-9_.\-!{}\\ ()]{1,260}$")
MAX_FILES = 20_000


@dataclass(frozen=True)
class AppEntry:
    app_id: str
    name: str
    source: str
    kind: str                      # "exe" | "shortcut" | "packaged"
    path: str = ""                 # exe / .lnk
    target: str = ""               # разрешённый exe (для ярлыков)
    arguments: str = ""
    working_dir: str = ""
    aumid: str = ""                # AppUserModelID пакетных приложений
    process_names: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()

    def exe_path(self) -> str:
        return self.target or (self.path if self.kind == "exe" else "")

    def to_dict(self) -> dict:
        d = dict(self.__dict__)
        d["process_names"], d["aliases"] = list(self.process_names), list(self.aliases)
        return d

    @staticmethod
    def from_dict(d: dict) -> "AppEntry":
        return AppEntry(
            app_id=str(d["app_id"]), name=str(d["name"]), source=str(d["source"]), kind=str(d["kind"]),
            path=str(d.get("path", "")), target=str(d.get("target", "")), arguments=str(d.get("arguments", "")),
            working_dir=str(d.get("working_dir", "")), aumid=str(d.get("aumid", "")),
            process_names=tuple(str(x) for x in d.get("process_names", ())),
            aliases=tuple(str(x) for x in d.get("aliases", ())))


@dataclass
class DiscoveryReport:
    entries: list[AppEntry] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped_broken: int = 0


class DiscoveryEnv(Protocol):
    def start_menu_roots(self) -> list[tuple[str, Path]]: ...
    def walk_shortcuts(self, root: Path) -> Iterable[Path]: ...
    def read_link(self, path: Path) -> LinkInfo | None: ...
    def isfile(self, path: str) -> bool: ...
    def app_paths(self) -> list[tuple[str, str]]: ...
    def uninstall_entries(self) -> list[dict[str, str]]: ...
    def packaged_apps(self) -> list[tuple[str, str]]: ...


def _exe_from_icon(value: str) -> str:
    m = _EXE_RE.match(os.path.expandvars(value or ""))
    return m.group(1).strip() if m else ""


def _exe_name(path: str) -> str:
    return re.split(r"[\\/]", path)[-1].casefold()


def _stem(path: str) -> str:
    name = re.split(r"[\\/]", path)[-1]
    return name[:-4] if name.lower().endswith((".exe", ".lnk")) else name


def valid_aumid(value: str) -> bool:
    return bool(value) and bool(_APPID_OK.fullmatch(value)) and "!" in value


def discover(env: DiscoveryEnv) -> DiscoveryReport:
    rep = DiscoveryReport()

    def safe(label: str, fn) -> None:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 — один источник не должен ломать остальные
            rep.errors.append(f"{label}: {type(exc).__name__}: {exc}")
            log.warning("app discovery source %s failed: %s", label, exc)

    def from_start_menu() -> None:
        count = 0
        for source, root in env.start_menu_roots():
            try:
                for lnk in env.walk_shortcuts(root):
                    count += 1
                    if count > MAX_FILES:
                        rep.errors.append("start_menu: file limit reached")
                        return
                    name = _stem(str(lnk))
                    if not fold(name) or _JUNK.search(name):
                        continue
                    info = env.read_link(lnk)
                    if info is None:
                        rep.errors.append(f"invalid shortcut: {lnk}")
                        rep.skipped_broken += 1
                        continue
                    target = info.target or ""
                    if target:
                        if not target.lower().endswith(".exe"):
                            continue                       # папки, .msc, .bat, .url — не приложения
                        if not env.isfile(target):
                            rep.skipped_broken += 1        # приложение удалено, ярлык остался
                            continue
                    rep.entries.append(AppEntry(
                        app_id=f"lnk:{str(lnk).casefold()}", name=name, source=source, kind="shortcut",
                        path=str(lnk), target=target, arguments=info.arguments, working_dir=info.working_dir,
                        process_names=(_exe_name(target),) if target else ()))
            except OSError as exc:
                rep.errors.append(f"start menu {root}: {exc}")

    def from_app_paths() -> None:
        for exe, path in env.app_paths():
            path = os.path.expandvars(str(path).strip().strip('"'))
            if not path.lower().endswith(".exe") or not env.isfile(path):
                continue
            rep.entries.append(AppEntry(
                app_id=f"exe:{path.casefold()}", name=_stem(exe), source=SRC_APP_PATHS, kind="exe",
                path=path, process_names=(_exe_name(path),)))

    def from_uninstall() -> None:
        for item in env.uninstall_entries():
            display = str(item.get("DisplayName", "")).strip()
            if not display or _JUNK_UNINSTALL.search(display) or _JUNK.search(display):
                continue
            if str(item.get("SystemComponent", "0")) == "1" or item.get("ParentKeyName"):
                continue
            exe = _exe_from_icon(str(item.get("DisplayIcon", "")))
            if not exe or "unins" in _exe_name(exe) or not env.isfile(exe):
                continue
            rep.entries.append(AppEntry(
                app_id=f"exe:{exe.casefold()}", name=display, source=SRC_UNINSTALL, kind="exe",
                path=exe, process_names=(_exe_name(exe),)))

    def from_packaged() -> None:
        for name, aumid in env.packaged_apps():
            if not valid_aumid(aumid) or not fold(name):
                continue
            rep.entries.append(AppEntry(app_id=f"pkg:{aumid.casefold()}", name=name, source=SRC_PACKAGED,
                                        kind="packaged", aumid=aumid))

    safe("start_menu", from_start_menu)
    safe("app_paths", from_app_paths)
    safe("registered", from_uninstall)
    safe("packaged", from_packaged)
    rep.entries = merge_duplicates(rep.entries)
    return rep


def merge_duplicates(entries: Iterable[AppEntry]) -> list[AppEntry]:
    """Одно приложение из нескольких источников → одна запись (приоритет: Пуск > App Paths > реестр)."""
    groups: dict[str, AppEntry] = {}
    for e in sorted(entries, key=lambda x: (SOURCE_PRIORITY.get(x.source, 9), x.name.casefold(), x.app_id)):
        key = (e.exe_path().casefold() if e.exe_path() else "") or f"name:{fold(e.name)}"
        cur = groups.get(key)
        if cur is None:
            groups[key] = e
        else:
            extra = tuple(sorted(set(cur.aliases) | {e.name, _stem(e.path or e.name)} - {cur.name}))
            groups[key] = AppEntry(**{**cur.__dict__, "aliases": extra})
    # одинаковые имена из разных источников без общего exe (ярлык «Пуск» без цели + пакетное)
    by_name: dict[str, AppEntry] = {}
    for e in groups.values():
        k = fold(e.name)
        old = by_name.get(k)
        if old is None or SOURCE_PRIORITY.get(e.source, 9) < SOURCE_PRIORITY.get(old.source, 9):
            by_name[k] = e
    return sorted(by_name.values(), key=lambda x: (fold(x.name), x.app_id))


# --------------------------------------------------------------------------- реальное окружение
_PS_COMMAND = "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"   # константа


class WindowsEnv:
    """Реальное окружение. Вне Windows возвращает пустые списки.

    ``runner`` — внедряемый ``jarvisai.winproc.ProcessRunner`` (контракт описан в winproc). Без него реальный
    runner выбирается в момент вызова; тесты передают детерминированный fake. ``platform`` и ``powershell``
    позволяют проверять Windows-ветки на любой ОС без обращения к реальной системе.
    """

    def __init__(self, runner: "winproc.ProcessRunner | None" = None, *, platform: str | None = None,
                 powershell: str | None = None) -> None:
        self._runner = runner
        self._platform = platform
        self._powershell = powershell

    def _is_windows(self) -> bool:
        return (self._platform or sys.platform) == "win32"

    def start_menu_roots(self) -> list[tuple[str, Path]]:
        appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        progdata = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        tail = Path("Microsoft") / "Windows" / "Start Menu" / "Programs"
        return [(SRC_START_USER, appdata / tail), (SRC_START_COMMON, progdata / tail)]

    def walk_shortcuts(self, root: Path) -> Iterable[Path]:
        if not root.is_dir():
            return
        for current, dirs, files in os.walk(root, onerror=lambda _e: None):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for f in files:
                if f.casefold().endswith(".lnk"):
                    yield Path(current) / f

    def read_link(self, path: Path) -> LinkInfo | None:
        return parse_lnk(path)

    def isfile(self, path: str) -> bool:
        try:
            return os.path.isfile(path)
        except (OSError, ValueError):
            return False

    def _registry_views(self):
        import winreg
        views = (0, getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0))
        return winreg, (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE), views

    def app_paths(self) -> list[tuple[str, str]]:
        if not self._is_windows():
            return []
        winreg, hives, views = self._registry_views()
        base = r"Software\Microsoft\Windows\CurrentVersion\App Paths"
        out: list[tuple[str, str]] = []
        for hive in hives:
            for view in views:
                try:
                    key = winreg.OpenKey(hive, base, 0, winreg.KEY_READ | view)
                except OSError:
                    continue
                with key:
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            sub = winreg.EnumKey(key, i)
                            with winreg.OpenKey(key, sub, 0, winreg.KEY_READ | view) as k2:
                                value, _ = winreg.QueryValueEx(k2, None)
                            out.append((sub, str(value)))
                        except OSError:
                            continue          # недоступный ключ — пропускаем
        return out

    def uninstall_entries(self) -> list[dict[str, str]]:
        if not self._is_windows():
            return []
        winreg, hives, views = self._registry_views()
        base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
        out: list[dict[str, str]] = []
        for hive in hives:
            for view in views:
                try:
                    key = winreg.OpenKey(hive, base, 0, winreg.KEY_READ | view)
                except OSError:
                    continue
                with key:
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            with winreg.OpenKey(key, winreg.EnumKey(key, i), 0, winreg.KEY_READ | view) as k2:
                                row: dict[str, str] = {}
                                for field_name in ("DisplayName", "DisplayIcon", "SystemComponent", "ParentKeyName"):
                                    try:
                                        row[field_name] = str(winreg.QueryValueEx(k2, field_name)[0])
                                    except OSError:
                                        pass
                            out.append(row)
                        except OSError:
                            continue
        return out

    def packaged_apps(self) -> list[tuple[str, str]]:
        if not self._is_windows():
            return []
        done = winproc.run_powershell(self._runner, _PS_COMMAND, powershell=self._powershell, timeout=10)
        if not done.ok or not done.stdout.strip():
            return []
        return [(str(r["Name"]), str(r["AppID"])) for r in winproc.parse_json_rows(done.stdout)
                if r.get("Name") and r.get("AppID")]
