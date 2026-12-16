"""Windows multimedia keys and safe explicit-browser resolution.

No shell, no synthesized passwords, no arbitrary user-supplied executable paths.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
from jarvisai.web_address import browser_url

from jarvisai.agent.nlu.interaction import BROWSERS
from jarvisai.core.types import ToolResult
from jarvisai import winproc

_BROWSER_EXE = {
    "chrome": ("chrome.exe",), "edge": ("msedge.exe",), "firefox": ("firefox.exe",),
    "yandex_browser": ("browser.exe",), "opera": ("opera.exe",),
    "opera_gx": ("opera.exe",), "brave": ("brave.exe",),
    "vivaldi": ("vivaldi.exe",), "chromium": ("chromium.exe",),
    "arc": ("arc.exe",), "waterfox": ("waterfox.exe",),
    "librewolf": ("librewolf.exe",), "zen": ("zen.exe",), "thorium": ("thorium.exe",),
}
_MEDIA_VK = {"play": 0xB3, "pause": 0xB3, "toggle": 0xB3, "next": 0xB0,
             "previous": 0xB1, "stop": 0xB2}


def safe_url(url: str) -> bool:
    return bool(browser_url(url, allow_bare=False))


def resolve_browser_exe(browser: str) -> Path | None:
    if browser not in BROWSERS or sys.platform != "win32":
        return None
    from jarvisai.tools.builtin import _find_registered_app_path
    # Opera GX and Chromium may use the same executable basename as a
    # different product. Do not pick that unrelated browser from App Paths.
    for exe in (() if browser in {"opera_gx", "chromium"} else _BROWSER_EXE[browser]):
        found = _find_registered_app_path(exe[:-4])
        if found and found.is_file() and found.name.casefold() == exe.casefold():
            return found
        system = shutil.which(exe)
        if system and Path(system).is_file():
            return Path(system)
    roots = [Path(v) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")
             if (v := os.environ.get(k))]
    rels = {
        "chrome": ("Google/Chrome/Application/chrome.exe",),
        "edge": ("Microsoft/Edge/Application/msedge.exe",),
        "firefox": ("Mozilla Firefox/firefox.exe",),
        "yandex_browser": ("Yandex/YandexBrowser/Application/browser.exe",),
        "brave": ("BraveSoftware/Brave-Browser/Application/brave.exe",),
        "opera": ("Opera/launcher.exe", "Opera Stable/launcher.exe"),
        "opera_gx": ("Opera GX/launcher.exe", "Opera GX Stable/launcher.exe"),
        "vivaldi": ("Vivaldi/Application/vivaldi.exe",),
        "chromium": ("Chromium/Application/chrome.exe",),
    }
    for root in roots:
        for sub in rels.get(browser, ()):
            candidate = root / sub
            if candidate.is_file():
                return candidate
    return None


def launch_browser_url(browser: str, url: str, *, spawn=None, resolver=None) -> ToolResult:
    if not safe_url(url):
        return ToolResult.failure("invalid_args", "Разрешены только безопасные http(s)-адреса.")
    if browser not in BROWSERS:
        return ToolResult.failure("not_supported", f"Браузер «{browser}» пока не поддерживается. Укажи установленный браузер.")
    executable = (resolver or resolve_browser_exe)(browser)
    if executable is None:
        return ToolResult.failure("not_found", f"Установленный браузер «{browser}» не найден.")
    if spawn is None and not winproc.desktop_allowed(f"browser.open_url({browser})"):
        return ToolResult.failure("not_supported", "Запуск браузера недоступен в тестовом окружении.")
    try:
        (spawn or winproc.default_popen())([str(executable), url], close_fds=True)
    except (OSError, ValueError) as exc:
        return ToolResult.failure("launch_failed", f"Не удалось открыть браузер: {type(exc).__name__}: {exc}")
    # Process creation confirms handoff only, not page load or video playback.
    return ToolResult.success("browser_launch_requested", browser=browser, url=url, verified=False)


def send_media_key(action: str, *, sender=None, api=None) -> ToolResult:
    if action not in _MEDIA_VK:
        return ToolResult.failure("invalid_args", "Неизвестная команда воспроизведения.")
    if sender is not None:
        try:
            ok = bool(sender(_MEDIA_VK[action]))
        except Exception:
            ok = False
    elif sys.platform != "win32" or not winproc.desktop_allowed(f"media.control({action})"):
        return ToolResult.failure("not_supported", "Управление мультимедиа доступно на Windows.")
    else:
        try:
            import ctypes
            user = api or ctypes.windll.user32
            user.keybd_event(_MEDIA_VK[action], 0, 0, 0)
            user.keybd_event(_MEDIA_VK[action], 0, 0x0002, 0)
            ok = True
        except Exception:
            ok = False
    if not ok:
        return ToolResult.failure("tool_error", "Windows не приняла мультимедийную клавишу.")
    return ToolResult.success("media_key_sent_unverified", action=action, verified=False,
                              note="Play и Pause используют одну Windows Media Play/Pause клавишу; состояние не подтверждено")
