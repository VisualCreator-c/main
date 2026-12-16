"""Кроссплатформенные базовые инструменты и безопасные обработчики приложений Windows.
Остальные инструменты управления окнами, вводом, громкостью и питанием регистрируются отдельным
Windows Control Engine (контракты описаны в agent/planner.py).
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import webbrowser
from pathlib import Path
from functools import lru_cache
from typing import Callable, Mapping
from urllib.parse import parse_qs, quote_plus, urlparse

from jarvisai import winproc
from jarvisai.core.types import Risk, ToolResult
from jarvisai.security.policy import Operation, PathPolicy
from jarvisai.tools.registry import Param, ToolRegistry, ToolSpec
from jarvisai.web_address import browser_url, same_site

log = logging.getLogger(__name__)

SEARCH_URLS = {"google": "https://www.google.com/search?q=", "yandex": "https://yandex.ru/search/?text=",
               "bing": "https://www.bing.com/search?q=", "duckduckgo": "https://duckduckgo.com/?q="}
_BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_SKIP_DIRS = {
    "appdata", "node_modules", "$recycle.bin", "windows", "program files", "program files (x86)",
    ".git", ".venv", "venv", "__pycache__", ".cache", "cache", "caches", "temp", "tmp",
    ".npm", ".cargo", ".rustup", "packages", "system volume information", "recovery",
    "$windows.~bt", "$windows.~ws", "windowsapps",
}
# Частые английские имена/слова, которые русская STT-модель может записать
# фонетически кириллицей. Точный алиас безопаснее общего агрессивного fuzzy-поиска.
_SPOKEN_EN_ALIASES = {
    "бюджет": "budget", "баджет": "budget",
    "инвойс": "invoice", "инвоис": "invoice",
    "репорт": "report", "отчет": "report", "отчёт": "report",
    "проект": "project", "проджект": "project",
    "саммари": "summary", "суммари": "summary",
    "митинг": "meeting", "драфт": "draft", "финал": "final",
    "квотерли": "quarterly", "ноутс": "notes",
    "презентейшн": "presentation", "эксель": "excel", "ворд": "word",
    "пдф": "pdf", "док": "doc", "докс": "docs",
    "стим": "steam", "стимм": "steam", "тим": "steam", "тимм": "steam",
    "дискорд": "discord", "хром": "chrome",
    "файрфокс": "firefox", "телеграм": "telegram", "спотифай": "spotify",
}
_FILE_QUERY_NOISE = {"с", "файл", "файла", "файлы", "документ", "документа", "название", "названием",
                      "имя", "именем", "английским", "английское", "латинским", "english",
                      "name", "named", "called", "file", "files", "document", "documents",
                      "the", "a", "an", "my"}

_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ы": "y", "э": "e", "ю": "yu", "я": "ya",
})


_APP_PROCESS_NAMES: dict[str, tuple[str, ...]] = {
    "minecraft": ("minecraft.windows.exe", "minecraft.exe"),
    # Launcher builds have shipped with both Win32 and packaged process names.
    "minecraft_launcher": ("minecraftlauncher.exe", "minecraft-launcher.exe", "minecraft_launcher.exe"),
    "steam": ("steam.exe",), "spotify": ("spotify.exe",),
    "yandex_browser": ("browser.exe",), "chrome": ("chrome.exe",),
    "firefox": ("firefox.exe",), "edge": ("msedge.exe",),
    "discord": ("discord.exe",), "telegram": ("telegram.exe",),
    "taskmgr": ("taskmgr.exe",), "explorer": ("explorer.exe",),
    "cmd": ("cmd.exe",), "powershell": ("powershell.exe", "pwsh.exe"),
    "terminal": ("windowsterminal.exe", "wt.exe"),
    "chatgpt": ("chatgpt.exe",), "claude": ("claude.exe", "claude desktop.exe"),
    "happ": ("happ.exe",),
    "cloudflare": ("cloudflare warp.exe", "cloudflare one client.exe", "cloudflare.exe"),
}


from jarvisai.apps.known import SEARCH_NAMES as _APP_SEARCH_NAMES  # noqa: E402  (единый источник)


def _app_words(value: str) -> tuple[str, ...]:
    value = unicodedata.normalize("NFKC", str(value)).casefold().replace("ё", "е")
    return tuple(re.findall(r"[a-zа-я0-9]+", value, flags=re.I))


def _find_start_menu_shortcut(name: str, roots: tuple[Path, ...] | list[Path] | None = None) -> Path | None:
    """Find a Start-menu/Desktop shortcut by its visible name; never executes user text as a command."""
    candidates = [name, *_APP_SEARCH_NAMES.get(name.casefold(), ())]
    query_forms = [words for candidate in candidates if (words := _app_words(candidate))]
    if not query_forms:
        return None
    if roots is None:
        appdata = Path(os.environ.get("APPDATA", str(Path.home() / "AppData" / "Roaming")))
        programdata = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        roots = (
            appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            programdata / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path.home() / "Desktop",
            Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop",
        )
    matches: list[tuple[float, Path]] = []
    visited = 0
    for root in roots:
        try:
            if not root.is_dir():
                continue
            for current, dirs, files in os.walk(root, onerror=lambda _exc: None):
                dirs[:] = [d for d in dirs if d.casefold() not in _SKIP_DIRS and not d.startswith(".")]
                for filename in files:
                    if not filename.casefold().endswith(".lnk"):
                        continue
                    visited += 1
                    if visited > 5000:
                        break
                    stem = Path(filename).stem
                    words = _app_words(stem)
                    if not words:
                        continue
                    best = 0.0
                    for query in query_forms:
                        query_text = " ".join(query)
                        best = max(best, _app_match_score(query_text, stem))
                        if query == words:
                            best = max(best, 1.0)
                        elif len(query) <= len(words) and any(words[i:i + len(query)] == query
                                                             for i in range(len(words) - len(query) + 1)):
                            best = max(best, 0.96)
                    if best:
                        matches.append((best, Path(current) / filename))
                if visited > 5000:
                    break
        except OSError:
            continue
        if visited > 5000:
            break
    if not matches:
        return None
    matches.sort(key=lambda item: (-item[0], str(item[1]).casefold()))
    # Exact/contained token matches are safe. Fuzzy-only matches need a clear margin.
    if matches[0][0] < 0.90:
        if len(matches) > 1 and matches[0][0] - matches[1][0] < 0.08:
            return None
    return matches[0][1]


def _find_registered_app_path(name: str) -> Path | None:
    """Read-only lookup in Windows App Paths registry keys."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        aliases = [name]
        aliases.extend(_APP_SEARCH_NAMES.get(name.casefold(), ()))
        aliases = [Path(a).name if a.casefold().endswith(".exe") else f"{Path(a).name}.exe" for a in aliases]
        roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
        views = (0, getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0))
        for hive in roots:
            for view in views:
                base = r"Software\Microsoft\Windows\CurrentVersion\App Paths"
                try:
                    with winreg.OpenKey(hive, base, 0, winreg.KEY_READ | view) as key:
                        for idx in range(winreg.QueryInfoKey(key)[0]):
                            subname = winreg.EnumKey(key, idx)
                            if subname.casefold() not in {a.casefold() for a in aliases}:
                                continue
                            with winreg.OpenKey(key, subname, 0, winreg.KEY_READ | view) as appkey:
                                value, _ = winreg.QueryValueEx(appkey, None)
                                path = Path(str(value).strip('"'))
                                if path.is_file():
                                    return path
                except OSError:
                    continue
    except Exception:
        return None
    return None


def _file_words(value: str) -> list[str]:
    value = unicodedata.normalize("NFKC", value)
    # Split CamelCase before casefolding: SteamSetup -> [Steam, Setup].
    value = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value)
    value = value.casefold().replace("ё", "е")
    return re.findall(r"[a-zа-я0-9]+", value, flags=re.I)


def _latinize(value: str) -> str:
    value = value.casefold().replace("ё", "е")
    value = value.replace("бю", "bu")
    value = value.replace("дж", "j").replace("кс", "x")
    return value.translate(_TRANSLIT)


def _english_sound_form(value: str) -> str:
    """Rough English pronunciation key used only as an additional file-name match form.

    It is intentionally conservative: the original spelling remains in the forms set and
    this key only helps Russian STT spell an English word approximately (Steam -> stim).
    """
    word = value.casefold()
    for old, new in (
        ("tch", "ch"), ("tion", "shn"), ("sion", "zhn"), ("dge", "j"),
        ("ph", "f"), ("ck", "k"), ("qu", "kw"), ("igh", "ai"),
        ("ea", "i"), ("ee", "i"), ("ie", "i"), ("oo", "u"),
        ("ou", "au"), ("ow", "au"),
    ):
        word = word.replace(old, new)
    word = re.sub(r"c(?=[eiy])", "s", word)
    word = re.sub(r"c(?![eiy])", "k", word)
    if len(word) > 3 and word.endswith("e"):
        word = word[:-1]
    if len(word) > 3 and word.endswith("y"):
        word = word[:-1] + "i"
    return word


def _file_word_forms(value: str) -> set[str]:
    word = value.casefold().replace("ё", "е")
    latin = _latinize(word)
    forms = {word, latin}
    if re.fullmatch(r"[a-z]+", word):
        forms.add(_english_sound_form(word))
    elif re.fullmatch(r"[a-z]+", latin):
        forms.add(_english_sound_form(latin))
    alias = _SPOKEN_EN_ALIASES.get(word)
    if alias:
        forms.add(alias)
        forms.add(_english_sound_form(alias))
    return {form for form in forms if form}


def _file_match_score(query: str, filename: str) -> float:
    """Exact/token/fuzzy score; Russian pronunciation of Latin names is compared transliterated."""
    q_words = [w for w in _file_words(query) if w not in _FILE_QUERY_NOISE]
    f_words = _file_words(filename)
    if not q_words or not f_words:
        return 0.0
    q_norm, f_norm = " ".join(q_words), " ".join(f_words)
    if q_norm in f_norm:
        return 1.0
    q_forms = [_file_word_forms(w) for w in q_words]
    f_forms = [_file_word_forms(w) for w in f_words]
    # Alias/transliteration matching is done per token, so a multi-word spoken
    # filename such as «квотерли репорт» resolves to quarterly_report.docx.
    scores: list[float] = []
    for q_set in q_forms:
        best = 0.0
        for f_set in f_forms:
            for qa in q_set:
                for fa in f_set:
                    if qa in fa or fa in qa:
                        best = max(best, 0.96 if min(len(qa), len(fa)) >= 4 else 0.9)
                    if min(len(qa), len(fa)) >= 4:
                        best = max(best, difflib.SequenceMatcher(None, qa, fa).ratio())
        if best < 0.68:
            return 0.0
        scores.append(best)
    return sum(scores) / len(scores)



_KNOWN_FOLDER_IDS = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}


def _windows_known_folder(name: str) -> Path | None:
    """Resolve the real Windows Shell folder, including OneDrive redirection."""
    if sys.platform != "win32" or name not in _KNOWN_FOLDER_IDS:
        return None
    if not winproc.desktop_allowed(f"SHGetKnownFolderPath({name})"):
        return None                               # под guard тестов реальные Known Folder API не вызываются
    try:
        import ctypes
        from ctypes import wintypes
        import uuid

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                        ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

        guid = GUID.from_buffer_copy(uuid.UUID(_KNOWN_FOLDER_IDS[name]).bytes_le)
        value = ctypes.c_wchar_p()
        shell32 = ctypes.windll.shell32
        sh_get_folder = shell32.SHGetKnownFolderPath
        try:
            sh_get_folder.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                                      ctypes.POINTER(ctypes.c_wchar_p)]
            sh_get_folder.restype = ctypes.c_long
        except Exception:
            pass
        result = sh_get_folder(ctypes.byref(guid), 0, None, ctypes.byref(value))
        if result != 0 or not value.value:
            return None
        resolved = Path(value.value)
        try:
            free_mem = ctypes.windll.ole32.CoTaskMemFree
            free_mem.argtypes = [ctypes.c_void_p]
            free_mem.restype = None
            free_mem(ctypes.cast(value, ctypes.c_void_p))
        except Exception:
            pass
        return resolved
    except Exception:
        return None


def known_dir(name: str, home: Path | None = None, *,
              resolver: Callable[[str], Path | None] | None = None) -> Path:
    """Resolve Windows Known Folders (including redirected Desktop/OneDrive) with portable fallback.

    Приоритет: 1) ``resolver`` (внедряется тестами/встраиванием); 2) явно переданный ``home`` — тогда реальные
    Known Folder API НЕ запрашиваются (путь строится только от ``home``); 3) production (``home=None``) —
    настоящий ``SHGetKnownFolderPath`` с учётом перенаправленного рабочего стола и OneDrive.
    """
    explicit_home = home is not None
    home = home or Path.home()
    base = {"desktop": ("Desktop", "Рабочий стол"), "documents": ("Documents", "Документы"),
            "downloads": ("Downloads", "Загрузки"), "pictures": ("Pictures", "Изображения"),
            "music": ("Music", "Музыка"), "videos": ("Videos", "Видео")}.get(name)
    if base is None:
        return Path(name)
    if resolver is not None:
        shell_path = resolver(name)
    elif explicit_home:
        shell_path = None
    else:
        shell_path = _windows_known_folder(name)
    if shell_path is not None:
        return shell_path
    for root in (home, home / "OneDrive"):
        for n in base:
            if (root / n).is_dir():
                return root / n
    return home / base[0]

def safe_folder_name(name: str) -> str | None:
    n = name.strip().rstrip(". ")
    if not n or len(n) > 100 or _BAD_NAME.search(n) or n.lower().split(".")[0] in _RESERVED:
        return None
    return n


def _app_match_score(query: str, display_name: str) -> float:
    """Conservative token matching for installed-app names, including Cyrillic STT spellings."""
    ignored = {"app", "application", "program", "приложение", "программу", "программа",
               "приложения", "the", "my", "software", "launcher", "лаунчер"}
    q_words = [w for w in _app_words(query) if w not in ignored]
    d_words = [w for w in _app_words(display_name) if w not in ignored]
    if not q_words or not d_words:
        return 0.0
    token_scores: list[float] = []
    for q in q_words:
        q_forms = _file_word_forms(q)
        best = 0.0
        for d in d_words:
            d_forms = _file_word_forms(d)
            for qf in q_forms:
                for df in d_forms:
                    if qf == df:
                        best = max(best, 1.0)
                    elif min(len(qf), len(df)) >= 5 and (qf in df or df in qf):
                        best = max(best, 0.94)
                    elif min(len(qf), len(df)) >= 4:
                        ratio = difflib.SequenceMatcher(None, qf, df).ratio()
                        # Short generic names (Word/Work, Paint/Point) need a higher bar.
                        if ratio >= (0.92 if min(len(qf), len(df)) <= 5 else 0.84):
                            best = max(best, ratio)
        if best < 0.78:
            return 0.0
        token_scores.append(best)
    return sum(token_scores) / len(token_scores)


def _app_query_score(query: str, display_name: str) -> float:
    """Match a canonical app id or any known display-name alias to an installed app."""
    variants = [query, *_APP_SEARCH_NAMES.get(query.casefold(), ())]
    return max((_app_match_score(variant, display_name) for variant in variants), default=0.0)


def _find_uninstall_app_exe(name: str) -> Path | None:
    """Resolve an installed Win32 app through uninstall metadata; never executes registry text."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:
        return None
    roots = (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE)
    views = (0, getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0))
    base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    matches: list[tuple[float, Path]] = []
    seen: set[tuple[str, str]] = set()
    for hive in roots:
        for view in views:
            try:
                root_key = winreg.OpenKey(hive, base, 0, winreg.KEY_READ | view)
            except OSError:
                continue
            try:
                for index in range(winreg.QueryInfoKey(root_key)[0]):
                    try:
                        subkey_name = winreg.EnumKey(root_key, index)
                        with winreg.OpenKey(root_key, subkey_name, 0, winreg.KEY_READ) as item:
                            values: dict[str, str] = {}
                            for field in ("DisplayName", "DisplayIcon", "InstallLocation"):
                                try:
                                    value, _kind = winreg.QueryValueEx(item, field)
                                    values[field] = str(value).strip()
                                except OSError:
                                    pass
                        display = values.get("DisplayName", "")
                        score = _app_query_score(name, display)
                        if score < 0.84:
                            continue
                        icon = os.path.expandvars(values.get("DisplayIcon", ""))
                        # DisplayIcon can be "C:\path\app.exe",0 or C:\path\app.exe,-1.
                        quoted = re.match(r'^\s*"([^"]+\.exe)"', icon, re.I)
                        plain = re.match(r"^\s*(.+?\.exe)(?:\s*,\s*-?\d+)?\s*$", icon, re.I)
                        candidate = Path(quoted.group(1) if quoted else plain.group(1) if plain else "")
                        if candidate.is_file():
                            key = (str(candidate).casefold(), display.casefold())
                            if key not in seen:
                                seen.add(key)
                                matches.append((score, candidate))
                        # A few installers omit DisplayIcon; try only an executable named after
                        # the product in its installation root, not an arbitrary first EXE.
                        install = Path(os.path.expandvars(values.get("InstallLocation", "").strip().strip('"')))
                        if install.is_dir():
                            for exe in install.glob("*.exe"):
                                if _app_match_score(name, exe.stem) >= 0.90 and exe.is_file():
                                    key = (str(exe).casefold(), display.casefold())
                                    if key not in seen:
                                        seen.add(key)
                                        matches.append((score, exe))
                    except (OSError, ValueError):
                        continue
            finally:
                try:
                    winreg.CloseKey(root_key)
                except OSError:
                    pass
    if not matches:
        return None
    matches.sort(key=lambda item: (-item[0], str(item[1]).casefold()))
    if len(matches) > 1 and matches[0][0] - matches[1][0] < 0.06:
        return None
    return matches[0][1]


@lru_cache(maxsize=1)
def _system_powershell() -> str | None:
    """Resolve Windows PowerShell even when the GUI process has an incomplete PATH."""
    found = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
    if found:
        return found
    root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    candidates = (
        root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe",
        root / "Sysnative" / "WindowsPowerShell" / "v1.0" / "powershell.exe",
    )
    return next((str(path) for path in candidates if path.is_file()), None)


_START_APPS_PS = "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"


def _read_start_apps(runner: "winproc.ProcessRunner | None" = None, *, platform_name: str | None = None,
                     powershell: str | None = None) -> tuple[tuple[str, str], ...]:
    """Read the Start Apps index (incl. packaged apps) with a fixed PS command; UTF-8 output, never raises."""
    if (platform_name or sys.platform) != "win32":
        return ()
    exe = powershell or _system_powershell()
    if not exe:
        return ()
    done = winproc.run_powershell(runner, _START_APPS_PS, powershell=exe, timeout=8)
    if not done.ok or not done.stdout.strip():
        return ()
    return tuple((str(r["Name"]), str(r["AppID"])) for r in winproc.parse_json_rows(done.stdout)
                 if r.get("Name") and r.get("AppID"))


@lru_cache(maxsize=1)
def _start_apps_index() -> tuple[tuple[str, str], ...]:
    """Cached production Start Apps index."""
    return _read_start_apps()


def _find_start_app_id(name: str, apps: Iterable[tuple[str, str]] | None = None) -> str | None:
    queries = [name, *_APP_SEARCH_NAMES.get(str(name).casefold(), ())]
    matches = [(max((_app_query_score(query, label) for query in queries), default=0.0), app_id)
               for label, app_id in (_start_apps_index() if apps is None else apps)]
    matches = [item for item in matches if item[0] >= 0.86]
    matches.sort(key=lambda item: (-item[0], item[1].casefold()))
    if not matches:
        return None
    if len(matches) > 1 and matches[0][0] - matches[1][0] < 0.07:
        return None
    return matches[0][1]


def _start_uri(uri: str, startfile: Callable[[str], object] | None = None) -> None:
    """Protocol activation through ``os.startfile`` (injectable; blocked under the hermetic guard)."""
    if startfile is None:
        if not winproc.desktop_allowed(f"startfile({uri})"):
            raise OSError("blocked by hermetic guard")
        startfile = os.startfile  # type: ignore[attr-defined]
    startfile(uri)


def _activate_app_id(app_id: str, popen: Callable[..., object] | None = None) -> bool:
    """Start a packaged app by AppUserModelID through explorer.exe (fixed argv, no shell)."""
    spawn = popen if popen is not None else winproc.default_popen()
    try:
        spawn(["explorer.exe", f"shell:AppsFolder\\{app_id}"], close_fds=True)
        return True
    except (OSError, ValueError):
        return False


def _launch_executable(path: str | Path, *, elevated: bool = False, arguments: str | None = None,
                       working_directory: str | None = None, new_console: bool = False,
                       popen: Callable[..., object] | None = None) -> bool:
    """Launch a resolved executable. Elevation always goes through the Windows UAC consent dialog."""
    target = str(path)
    if not target:
        return False
    if elevated:
        if sys.platform != "win32":
            return False
        if not winproc.desktop_allowed(f"ShellExecute(runas,{target})"):
            return False
        try:
            import ctypes
            # ShellExecute("runas") asks Windows to display its normal UAC consent UI.
            # Use pointer-sized HINSTANCE return type (default ctypes c_int truncates on x64).
            shell_execute = ctypes.windll.shell32.ShellExecuteW
            try:
                shell_execute.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                          ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int)
                shell_execute.restype = ctypes.c_void_p
            except Exception:
                pass
            # No shell command string is interpreted; target and arguments are resolved internally.
            result = shell_execute(None, "runas", target, arguments or None,
                                   working_directory or None, 1)
            return int(result or 0) > 32
        except Exception:
            return False
    try:
        argv = [target]
        if arguments:
            # Shortcut arguments are metadata read from a trusted Start-menu link,
            # not concatenated with the user's spoken input.
            import shlex
            argv.extend(shlex.split(arguments, posix=False))
        flags = 0
        if new_console:
            # A GUI-launched Jarvis has no console to inherit. CMD/PowerShell need their own.
            flags |= int(getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010))
        kwargs = {"cwd": working_directory or None, "close_fds": True}
        if flags:
            kwargs["creationflags"] = flags
        (popen if popen is not None else winproc.default_popen())(argv, **kwargs)
        return True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _shortcut_target(shortcut: Path) -> tuple[str, str, str] | None:
    """Resolve a .lnk target through the Windows Shell COM object for elevated launch."""
    try:
        try:
            import win32com.client  # type: ignore[import-not-found]
            shell = win32com.client.Dispatch("WScript.Shell")
        except Exception:
            import comtypes.client  # type: ignore[import-not-found]
            shell = comtypes.client.CreateObject("WScript.Shell")
        link = shell.CreateShortcut(str(shortcut))
        target = str(getattr(link, "TargetPath", "") or "").strip()
        args = str(getattr(link, "Arguments", "") or "").strip()
        cwd = str(getattr(link, "WorkingDirectory", "") or "").strip()
        if target and Path(target).is_file():
            return target, args, cwd
    except Exception:
        return None
    return None


class AmbiguousApp(Exception):
    """Запросу соответствует несколько приложений — нужно уточнение, а не случайный выбор."""

    def __init__(self, name: str, candidates: tuple[str, ...]) -> None:
        super().__init__(name)
        self.name, self.candidates = name, tuple(candidates)


class AppLaunchFailed(Exception):
    """Приложение найдено, но ОС отказалась его запускать."""


def _launch_windows_app(name: str | None, *, elevated: bool = False,
                        popen: Callable[..., object] | None = None,
                        start_app_id: Callable[[str], str | None] | None = None,
                        startfile: Callable[[str], object] | None = None) -> bool:
    """Launch an installed Windows app by executable, registry, Start-menu link or AppID.

    Elevated launches use ShellExecuteW/"runas", which leaves authorization to UAC.
    Packaged UWP/MSIX apps cannot generally be elevated this way and are not silently
    launched without elevation when the user explicitly requested administrator rights.
    """
    if sys.platform != "win32" or not isinstance(name, str):
        return False
    app_name = name.strip().casefold()
    if not app_name:
        return False

    # Protocol activation is convenient for ordinary launches but cannot request UAC.
    if not elevated and app_name == "steam":
        try:
            _start_uri("steam://open/main", startfile)
            return True
        except (AttributeError, OSError):
            pass
    if not elevated and app_name == "spotify":
        try:
            _start_uri("spotify:", startfile)
            return True
        except (AttributeError, OSError):
            pass

    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    executables = {
        "explorer": "explorer.exe", "calculator": "calc.exe", "notepad": "notepad.exe",
        "paint": "mspaint.exe", "terminal": "wt.exe", "taskmgr": "taskmgr.exe",
        "chrome": "chrome.exe", "firefox": "firefox.exe", "edge": "msedge.exe",
        "cmd": "cmd.exe", "powershell": "powershell.exe",
    }

    # Deterministic system paths work even when the GUI process PATH is incomplete.
    explicit_paths: list[Path] = []
    app_arguments: str | None = None
    new_console = False
    if app_name == "cmd":
        explicit_paths = [system_root / "System32" / "cmd.exe"]
        app_arguments, new_console = "/K", True
    elif app_name == "powershell":
        explicit_paths = [system_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"]
        # PowerShell 7 (pwsh) is preferred when installed; otherwise use inbox Windows PowerShell.
        pwsh = shutil.which("pwsh.exe")
        if pwsh:
            explicit_paths.insert(0, Path(pwsh))
        app_arguments, new_console = "-NoExit -NoLogo", True
    elif app_name == "terminal":
        wt = shutil.which("wt.exe")
        explicit_paths = [Path(wt)] if wt else []

    if app_name in {"minecraft", "minecraft_launcher"}:
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        roots = [Path(os.environ.get(k, "")) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)") if os.environ.get(k)]
        candidates = [
            local / "Programs" / "Minecraft Launcher" / "MinecraftLauncher.exe",
            local / "Minecraft Launcher" / "MinecraftLauncher.exe",
        ]
        candidates.extend(root / "Minecraft Launcher" / "MinecraftLauncher.exe" for root in roots)
        candidates.extend(root / "Minecraft Launcher" / "Minecraft.exe" for root in roots)
        for candidate_path in candidates:
            if candidate_path.is_file() and _launch_executable(candidate_path, elevated=elevated, popen=popen):
                return True
        # Store/Bedrock app activation is not compatible with runas elevation.
        if not elevated and app_name == "minecraft":
            minecraft_id = (start_app_id or _find_start_app_id)("Minecraft")
            if minecraft_id and _activate_app_id(minecraft_id, popen):
                return True

    if app_name == "yandex_browser":
        program_roots = [Path(os.environ.get(k, "")) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)") if os.environ.get(k)]
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        yandex_paths = [local / "Yandex" / "YandexBrowser" / "Application" / "browser.exe"]
        yandex_paths.extend(root / "Yandex" / "YandexBrowser" / "Application" / "browser.exe"
                            for root in program_roots)
        for candidate_path in yandex_paths:
            if candidate_path.is_file() and _launch_executable(candidate_path, elevated=elevated, popen=popen):
                return True

    if app_name in executables:
        executable = executables[app_name]
        candidate = next((path for path in explicit_paths if path.is_file()), None)
        resolved = shutil.which(executable)
        if candidate is None and resolved:
            candidate = Path(resolved)
        if candidate is not None and candidate.is_file() and _launch_executable(
                candidate, elevated=elevated, arguments=app_arguments,
                new_console=new_console and not elevated, popen=popen):
            return True

    # Stage 6.4E: единый каталог (Пуск, App Paths, реестр, Store) с проверкой неоднозначности.
    try:
        from jarvisai.apps.runtime import default_app_launcher
        outcome = default_app_launcher().launch(name, _APP_SEARCH_NAMES.get(app_name, ()), elevated=elevated, popen=popen)
    except Exception:  # каталог не должен ломать запуск: ниже остаётся прежний поиск
        outcome = None
    if outcome is not None:
        if outcome.status == "launched":
            return True
        if outcome.status == "ambiguous":
            raise AmbiguousApp(name, outcome.candidates)
        if outcome.code == "launch_failed":
            raise AppLaunchFailed(outcome.detail)

    # Cloudflare renamed the WARP GUI to "Cloudflare One Client" in newer builds.
    # Some installations have no discoverable Start-menu shortcut. The vendor's
    # documented executable location is a safe fallback (not a guessed exe name
    # from user text). Only launch a file that actually exists.
    if app_name == "cloudflare":
        program_roots = [Path(os.environ[k]) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)")
                         if os.environ.get(k)]
        program_roots.append(Path(r"C:\Program Files"))
        for root in program_roots:
            candidate = root / "Cloudflare" / "Cloudflare WARP" / "Cloudflare WARP.exe"
            if candidate.is_file() and _launch_executable(candidate, elevated=elevated, popen=popen):
                return True

    # Generic installed app lookup (запасной путь): App Paths, Start-menu shortcuts and uninstall metadata.
    registered = _find_registered_app_path(name)
    if registered and _launch_executable(registered, elevated=elevated, popen=popen):
        return True

    shortcut = _find_start_menu_shortcut(name)
    if shortcut:
        if not elevated:
            try:
                if not winproc.desktop_allowed(f"startfile({shortcut})"):
                    raise OSError("blocked")
                os.startfile(str(shortcut))  # type: ignore[attr-defined]
                return True
            except (AttributeError, OSError):
                pass
        else:
            details = _shortcut_target(shortcut)
            if details:
                target, args, cwd = details
                if _launch_executable(target, elevated=True, arguments=args, working_directory=cwd,
                                      popen=popen):
                    return True

    # Store/UWP apps can be activated through AppsFolder, but Windows does not expose
    # a general supported UAC-elevation path for them.
    if not elevated:
        app_id = (start_app_id or _find_start_app_id)(name)
        if app_id and _activate_app_id(app_id, popen):
            return True

    installed_exe = _find_uninstall_app_exe(name)
    if installed_exe and _launch_executable(installed_exe, elevated=elevated, popen=popen):
        return True

    # Last fallback: a single safe executable name from PATH/WindowsApps only.
    safe_name = Path(name).name
    if re.fullmatch(r"[A-Za-z0-9_.-]{1,80}(?:\.exe)?", safe_name, re.I):
        candidate_name = safe_name if safe_name.lower().endswith(".exe") else safe_name + ".exe"
        resolved = shutil.which(candidate_name)
        if not resolved:
            local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
            windows_apps = local / "Microsoft" / "WindowsApps" / candidate_name
            if windows_apps.is_file():
                resolved = str(windows_apps)
        if resolved and _launch_executable(resolved, elevated=elevated, popen=popen):
            return True
    return False



def _app_title_matches(raw_name: str, window_title: str) -> bool:
    """Match a visible top-level title to an app alias without fuzzy substring guesses."""
    wanted = str(raw_name or "").casefold().replace("_", " ").strip()
    title_words = _app_words(window_title)
    if not wanted or not title_words:
        return False
    aliases = [wanted, *_APP_SEARCH_NAMES.get(str(raw_name or "").casefold(), ())]
    for alias in aliases:
        words = _app_words(alias)
        if not words or len(words) > len(title_words):
            continue
        if any(title_words[i:i + len(words)] == words for i in range(len(title_words) - len(words) + 1)):
            return True
    return False


def _hwnd_is_open(api: object, hwnd: int) -> bool | None:
    """True when the window still exists and is visible; None when the API cannot verify."""
    is_window = getattr(api, "IsWindow", None)
    is_visible = getattr(api, "IsWindowVisible", None)
    if not callable(is_window):
        return None
    try:
        if not bool(is_window(hwnd)):
            return False
        return bool(is_visible(hwnd)) if callable(is_visible) else True
    except Exception:
        return None


def _wait_window_closed(api: object, hwnd: int, timeout: float = 0.45) -> bool | None:
    deadline = time.monotonic() + timeout
    observed = False
    while time.monotonic() < deadline:
        state = _hwnd_is_open(api, hwnd)
        if state is False:
            return True
        if state is True:
            observed = True
        time.sleep(0.04)
    state = _hwnd_is_open(api, hwnd)
    if state is False:
        return True
    if state is True or observed:
        return False
    return None


def _send_alt_f4(api: object) -> bool:
    keybd_event = getattr(api, "keybd_event", None)
    if not callable(keybd_event):
        return False
    keyup = 0x0002
    try:
        keybd_event(0x12, 0, 0, 0)       # Alt down
        keybd_event(0x73, 0, 0, 0)       # F4 down
        keybd_event(0x73, 0, keyup, 0)   # F4 up
        keybd_event(0x12, 0, keyup, 0)   # Alt up
        return True
    except Exception:
        # Release modifiers even when a driver/API call fails halfway through.
        try:
            keybd_event(0x73, 0, keyup, 0)
            keybd_event(0x12, 0, keyup, 0)
        except Exception:
            pass
        return False


def _focus_window_for_close(api: object, hwnd: int) -> bool:
    """Bring a target window forward, using thread-input attachment when Windows permits it."""
    get_foreground = getattr(api, "GetForegroundWindow", None)
    set_foreground = getattr(api, "SetForegroundWindow", None)
    if not callable(get_foreground) or not callable(set_foreground):
        return False
    try:
        restore = getattr(api, "ShowWindow", None)
        if callable(restore):
            restore(hwnd, 9)  # SW_RESTORE
        bring = getattr(api, "BringWindowToTop", None)
        if callable(bring):
            bring(hwnd)
        current = int(get_foreground() or 0)
        if current == int(hwnd):
            return True

        # Windows may reject SetForegroundWindow when the caller is not the foreground
        # process. Temporarily attach input queues where possible, then always detach.
        attach = getattr(api, "AttachThreadInput", None)
        get_thread = getattr(api, "GetWindowThreadProcessId", None)
        if callable(attach) and callable(get_thread):
            try:
                import ctypes
                kernel32 = ctypes.windll.kernel32
                current_thread = int(kernel32.GetCurrentThreadId())
                target_thread = int(get_thread(hwnd, None) or 0)
                foreground_thread = int(get_thread(current, None) or 0) if current else 0
                attached: list[int] = []
                for thread_id in {target_thread, foreground_thread} - {0, current_thread}:
                    if attach(current_thread, thread_id, True):
                        attached.append(thread_id)
                try:
                    set_foreground(hwnd)
                    set_focus = getattr(api, "SetFocus", None)
                    if callable(set_focus):
                        set_focus(hwnd)
                finally:
                    for thread_id in reversed(attached):
                        try:
                            attach(current_thread, thread_id, False)
                        except Exception:
                            pass
            except Exception:
                set_foreground(hwnd)
        else:
            set_foreground(hwnd)
        return int(get_foreground() or 0) == int(hwnd)
    except Exception:
        return False


def _send_close_message(api: object, hwnd: int, message: int, wparam: int = 0, lparam: int = 0) -> bool:
    """Send a non-blocking close request with timeout; fall back to PostMessage."""
    sender = getattr(api, "SendMessageTimeoutW", None)
    if callable(sender):
        try:
            import ctypes
            result = ctypes.c_size_t()
            # SMTO_BLOCK | SMTO_ABORTIFHUNG; cap a misbehaving window at 900 ms.
            return bool(sender(hwnd, message, wparam, lparam, 0x0001 | 0x0002,
                               900, ctypes.byref(result)))
        except Exception:
            pass
    post = getattr(api, "PostMessageW", None)
    if callable(post):
        try:
            return bool(post(hwnd, message, wparam, lparam))
        except Exception:
            return False
    return False


def _request_window_close(api: object, hwnd: int, *, focus_if_needed: bool = False) -> tuple[bool, str]:
    """Request a graceful close using several Win32 routes; never terminate the process."""
    wm_close, wm_syscommand, sc_close = 0x0010, 0x0112, 0xF060
    sent = _send_close_message(api, hwnd, wm_close)
    closed = _wait_window_closed(api, hwnd, 0.65)
    if closed is True:
        return True, "wm_close"

    # Some apps handle SC_CLOSE but ignore WM_CLOSE (including some packaged windows).
    sent = _send_close_message(api, hwnd, wm_syscommand, sc_close, 0) or sent
    closed = _wait_window_closed(api, hwnd, 0.55)
    if closed is True:
        return True, "system_close"

    is_foreground = False
    if focus_if_needed:
        is_foreground = _focus_window_for_close(api, hwnd)
    else:
        try:
            is_foreground = int(api.GetForegroundWindow() or 0) == int(hwnd)
        except Exception:
            pass

    if is_foreground and _send_alt_f4(api):
        closed = _wait_window_closed(api, hwnd, 0.8)
        if closed is True:
            return True, "alt_f4"
        if closed is None:
            return True, "alt_f4_sent_unverified"

    # On minimal/test adapters where IsWindow is not exposed, report only that a
    # request was sent; native Windows always exposes IsWindow for real verification.
    if closed is None and sent:
        return True, "close_requested_unverified"
    return False, "window_rejected_close"


def _process_matches_app(canonical: str, info: Mapping[str, object]) -> bool:
    """Match process metadata conservatively; never treat the Minecraft game as its launcher."""
    proc_name = str(info.get("name") or "").casefold()
    exe_names = set(_APP_PROCESS_NAMES.get(canonical, ()))
    if proc_name and proc_name in exe_names:
        return True
    if canonical == "minecraft_launcher":
        exe = str(info.get("exe") or "")
        cmdline = info.get("cmdline") or ()
        if isinstance(cmdline, str):
            command_text = cmdline
        else:
            try:
                command_text = " ".join(str(part) for part in cmdline)
            except TypeError:
                command_text = ""
        details = (exe + " " + command_text).casefold().replace("/", "\\")
        # Some packaged builds use a generic Minecraft.exe filename. Require the
        # install path or command line to identify the launcher specifically.
        launcher_markers = ("minecraft launcher", "minecraftlauncher", "minecraft_launcher",
                            "minecraft-launcher", "minecraft launcher preview")
        return any(marker in details for marker in launcher_markers)
    return False


def _close_named_app(name: str | None, api: object | None = None, *, window_manager=None) -> ToolResult:
    """Close an identified window; ambiguous matches require clarification."""
    if not name or not str(name).strip():
        return _window_action("close", api)
    if window_manager is not None or api is None or str(name).strip().casefold() in {"browser", "web browser", "браузер", "интернет"}:
        # Named production closes use the same resolver as all other window actions.
        # The explicit low-level adapter remains for legacy integrations.
        if window_manager is None:
            if sys.platform == "win32" and not winproc.desktop_allowed("close_named_app"):
                return ToolResult.failure("denied", "Desktop operations are disabled")
            from jarvisai.winctl.manager import default_window_manager
            window_manager = default_window_manager()
        return _window_result(window_manager.act("close", str(name).strip()), str(name).strip())
    if sys.platform != "win32":
        return ToolResult.failure("not_supported", "closing named applications requires Windows")
    raw = str(name).strip()
    canonical = raw.casefold()
    exe_names = set(_APP_PROCESS_NAMES.get(canonical, ()))
    if not exe_names:
        stem = Path(raw).stem.casefold()
        if stem:
            exe_names.update({stem, f"{stem}.exe"})
    try:
        import psutil
        pids: set[int] = set()
        for proc in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
            try:
                info = proc.info
                process_name = str(info.get("name") or "").casefold()
                # Curated aliases have special safeguards (notably Minecraft vs Launcher).
                # For an otherwise unknown but explicit app name, an exact EXE-name match is safe.
                if (_process_matches_app(canonical, info)
                        or (canonical not in _APP_PROCESS_NAMES and process_name in exe_names)):
                    pids.add(int(info["pid"]))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, AttributeError, TypeError):
                continue
    except Exception as exc:
        return ToolResult.failure("tool_error", f"process lookup failed: {type(exc).__name__}")
    try:
        if api is None:
            if not winproc.desktop_allowed("close_named_app"):
                return ToolResult.failure("not_supported", "window access blocked by test guard")
            import ctypes
            api = ctypes.windll.user32
        import ctypes
        from ctypes import wintypes
        enum_proc_type = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
        enum_proc = enum_proc_type(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        hwnds: list[int] = []

        def collect(hwnd, _lparam):
            try:
                if not api.IsWindowVisible(hwnd):
                    return True
                pid = wintypes.DWORD()
                api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                title = ""
                length_fn = getattr(api, "GetWindowTextLengthW", None)
                text_fn = getattr(api, "GetWindowTextW", None)
                if callable(length_fn) and callable(text_fn):
                    length = max(0, min(512, int(length_fn(hwnd))))
                    if length:
                        buffer = ctypes.create_unicode_buffer(length + 1)
                        text_fn(hwnd, buffer, len(buffer))
                        title = buffer.value
                title_match = _app_title_matches(raw, title)
                if int(pid.value) in pids or title_match:
                    hwnds.append(int(getattr(hwnd, "value", hwnd) or 0))
            except Exception:
                return True
            return True

        callback = enum_proc(collect)
        enum_fn = api.EnumWindows
        try:
            enum_fn.argtypes = (enum_proc, wintypes.LPARAM)
            enum_fn.restype = wintypes.BOOL
        except Exception:
            pass
        if not enum_fn(callback, 0):
            return ToolResult.failure("tool_error", "could not enumerate application windows")
        if not hwnds:
            return ToolResult.failure("not_found", raw)
        closed = 0
        failed: list[int] = []
        for hwnd in hwnds:
            ok, _method = _request_window_close(api, hwnd, focus_if_needed=True)
            if ok:
                closed += 1
            else:
                failed.append(hwnd)
        if closed and not failed:
            return ToolResult.success("app_closed", app=raw, windows_closed=closed)
        if closed:
            return ToolResult.success("app_partially_closed", app=raw, windows_closed=closed,
                                      windows_not_confirmed=len(failed))
        return ToolResult.failure("close_not_confirmed", f"Windows did not confirm closing {raw}",
                                  app=raw, windows_not_confirmed=len(failed))
    except Exception as exc:
        return ToolResult.failure("tool_error", f"close request failed: {type(exc).__name__}: {exc}")


def _cpu_model() -> str | None:
    """Return OS-provided CPU model text without guessing from the architecture."""
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if str(value).strip():
                    return str(value).strip()
        except Exception:
            pass
    value = platform.processor().strip()
    if value:
        return value
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.lower().startswith(("model name", "hardware")) and ":" in line:
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return None


def _gpu_specs(runner: "winproc.ProcessRunner | None" = None, *, platform_name: str | None = None,
               powershell: str | None = None) -> dict[str, object]:
    """Query Windows display adapter names and reported memory via a fixed, read-only CIM command."""
    if (platform_name or sys.platform) != "win32":
        return {}
    exe = powershell or winproc.find_powershell()
    if not exe:
        return {}
    command = ("Get-CimInstance Win32_VideoController | "
               "Select-Object Name,AdapterRAM | ConvertTo-Json -Compress")
    done = winproc.run_powershell(runner, command, powershell=exe, timeout=5)
    if not done.ok or not done.stdout.strip():
        return {}
    valid = [row for row in winproc.parse_json_rows(done.stdout) if row.get("Name")
             and "basic display" not in str(row["Name"]).casefold()
             and "basic render" not in str(row["Name"]).casefold()]
    if not valid:
        return {}
    row = valid[0]
    result: dict[str, object] = {"gpu_name": str(row["Name"]).strip()}
    try:
        adapter_ram = int(row.get("AdapterRAM") or 0)
        if adapter_ram > 0:
            result["gpu_vram_gb"] = round(adapter_ram / 2**30, 1)
    except (TypeError, ValueError, OverflowError):
        pass
    return result


def _open_performance_manager() -> ToolResult:
    """Open Windows Task Manager from any foreground application."""
    if sys.platform != "win32":
        return ToolResult.failure("not_supported", "Task Manager is available only on Windows")
    executable = shutil.which("taskmgr.exe")
    if not executable:
        system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        candidate = system_root / "System32" / "Taskmgr.exe"
        executable = str(candidate) if candidate.is_file() else None
    if not executable:
        return ToolResult.failure("not_found", "Task Manager")
    try:
        winproc.default_popen()([executable], close_fds=True)
        return ToolResult.success("task_manager_opened", executable=executable)
    except (OSError, ValueError) as exc:
        return ToolResult.failure("tool_error", f"Task Manager launch failed: {type(exc).__name__}")


def _minimize_all_windows(api: object) -> ToolResult:
    """Minimize visible top-level windows individually, then use Win+M as a shell fallback."""
    enum_fn = getattr(api, "EnumWindows", None)
    show_async = getattr(api, "ShowWindowAsync", None)
    show = getattr(api, "ShowWindow", None)
    is_visible = getattr(api, "IsWindowVisible", None)
    is_iconic = getattr(api, "IsIconic", None)
    if not callable(enum_fn) or not callable(is_visible) or not (callable(show_async) or callable(show)):
        if _send_alt_shortcut(api, "m"):
            return ToolResult.success("minimize_requests_sent", shortcut="Win+M")
        return ToolResult.failure("not_supported", "Windows window enumeration is unavailable")

    import ctypes
    from ctypes import wintypes
    enum_proc_type = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
    enum_proc = enum_proc_type(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    handles: list[int] = []
    shell_classes = {"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd"}
    get_class = getattr(api, "GetClassNameW", None)

    def collect(hwnd, _lparam):
        try:
            if not is_visible(hwnd):
                return True
            if callable(is_iconic) and is_iconic(hwnd):
                return True
            class_name = ""
            if callable(get_class):
                buf = ctypes.create_unicode_buffer(256)
                get_class(hwnd, buf, len(buf))
                class_name = buf.value.casefold()
            if class_name in shell_classes:
                return True
            handles.append(int(getattr(hwnd, "value", hwnd) or 0))
        except Exception:
            return True
        return True

    callback = enum_proc(collect)
    try:
        enum_fn.argtypes = (enum_proc, wintypes.LPARAM)
        enum_fn.restype = wintypes.BOOL
    except Exception:
        pass
    if not enum_fn(callback, 0):
        # Shell-level fallback can still work if an unusual window hook prevents enumeration.
        if _send_alt_shortcut(api, "m"):
            return ToolResult.success("minimize_requests_sent", shortcut="Win+M", enumeration_failed=True)
        return ToolResult.failure("tool_error", "could not enumerate visible windows")
    if not handles:
        return ToolResult.success("already_minimized", windows_minimized=0, windows_remaining=0)

    changed = 0
    for hwnd in handles:
        try:
            if callable(show_async):
                show_async(hwnd, 6)  # SW_MINIMIZE, asynchronous to avoid hung windows
            else:
                show(hwnd, 6)
        except Exception:
            continue

    # Give DWM a short moment to apply the requests, then use SC_MINIMIZE and
    # ShowWindow for windows that ignored the asynchronous request.
    time.sleep(0.12)
    remaining = []
    if callable(is_iconic):
        remaining = [hwnd for hwnd in handles if not bool(is_iconic(hwnd)) and bool(is_visible(hwnd))]
    for hwnd in remaining:
        try:
            post = getattr(api, "PostMessageW", None)
            if callable(post):
                post(hwnd, 0x0112, 0xF020, 0)  # WM_SYSCOMMAND / SC_MINIMIZE
            if callable(show):
                show(hwnd, 6)
        except Exception:
            continue
    if callable(is_iconic):
        time.sleep(0.12)
        remaining = [hwnd for hwnd in handles if not bool(is_iconic(hwnd)) and bool(is_visible(hwnd))]
        changed = len(handles) - len(remaining)
    # SW_FORCEMINIMIZE is designed for windows whose UI thread is not responding.
    # It changes window state only; it does not terminate the application.
    if remaining:
        for hwnd in remaining:
            try:
                if callable(show_async):
                    show_async(hwnd, 11)  # SW_FORCEMINIMIZE
                elif callable(show):
                    show(hwnd, 11)
            except Exception:
                continue
        time.sleep(0.15)
        remaining = [hwnd for hwnd in remaining if not bool(is_iconic(hwnd)) and bool(is_visible(hwnd))]
        changed = len(handles) - len(remaining)
    # Win+M is the final independent shell fallback (not Win+D, which toggles state).
    shortcut_sent = False
    if remaining:
        shortcut_sent = _send_alt_shortcut(api, "m")
        if shortcut_sent:
            time.sleep(0.25)
            remaining = [hwnd for hwnd in remaining if not bool(is_iconic(hwnd)) and bool(is_visible(hwnd))]
            changed = len(handles) - len(remaining)
    if remaining:
        return ToolResult.failure("partial_minimize",
                                  f"Свёрнуто {changed} из {len(handles)} окон. Осталось {len(remaining)}.",
                                  windows_minimized=changed, windows_remaining=len(remaining),
                                  **({"shortcut": "Win+M"} if shortcut_sent else {}))
    if not callable(is_iconic):
        return ToolResult.success("minimize_requests_sent", windows_requested=len(handles))
    return ToolResult.success("minimized_all", windows_minimized=changed, windows_remaining=0)


def _send_alt_shortcut(api: object, key: str) -> bool:
    keybd_event = getattr(api, "keybd_event", None)
    if not callable(keybd_event):
        return False
    keycode = {"m": 0x4D}.get(key.casefold())
    if keycode is None:
        return False
    keyup = 0x0002
    try:
        keybd_event(0x5B, 0, 0, 0)
        keybd_event(keycode, 0, 0, 0)
        keybd_event(keycode, 0, keyup, 0)
        keybd_event(0x5B, 0, keyup, 0)
        return True
    except Exception:
        try:
            keybd_event(keycode, 0, keyup, 0)
            keybd_event(0x5B, 0, keyup, 0)
        except Exception:
            pass
        return False


def _window_result(res: object, target: str) -> ToolResult:
    """WindowOpResult → ToolResult (структурный, без ложного успеха)."""
    action, code = res.action, res.code                       # type: ignore[attr-defined]
    if target.startswith("window-ref:"):
        target = res.title or "selected window"
    data = {"target": target, "action": action, "title": res.title, "outcome": code}   # type: ignore[attr-defined]
    if action == "close" and code == "pending":
        return ToolResult.failure("close_not_confirmed", "The window is still open; it may require confirmation.", **data)
    if res.ok:                                                # type: ignore[attr-defined]
        return ToolResult.success(code or "ok", **data)
    if code == "ambiguous":
        return ToolResult.failure("ambiguous", "several windows match", candidates=list(res.candidates),  # type: ignore[attr-defined]
                                  candidate_targets=list(getattr(res, "candidate_targets", ())), slot="app", **data)
    mapped = {"gone": "not_found", "not_found": "not_found", "access_denied": "access_denied",
              "focus_denied": "focus_denied", "no_effect": "tool_error", "unsupported": "not_supported"}
    return ToolResult.failure(mapped.get(code, "tool_error"), res.detail or code, **data)  # type: ignore[attr-defined]


def _window_action(action: str, api: object | None = None) -> ToolResult:
    """Управление окнами через Win32: перечисление, проверка и безопасные fallback."""
    if api is None:
        if sys.platform != "win32":
            return ToolResult.failure("not_supported", "window controls require Windows")
        if not winproc.desktop_allowed(f"window_action({action})"):
            return ToolResult.failure("not_supported", "window controls blocked by test guard")
        if action in {"close", "minimize", "maximize", "restore"}:
            from jarvisai.winctl.manager import default_window_manager
            return _window_result(default_window_manager().act_current(action), "")
        try:
            import ctypes
            api = ctypes.windll.user32
        except Exception as exc:  # noqa: BLE001
            return ToolResult.failure("tool_error", f"Win32 API unavailable: {exc}")
    try:
        if action == "minimize_all":
            return _minimize_all_windows(api)
        if action == "switch":
            keybd_event = getattr(api, "keybd_event", None)
            if not callable(keybd_event):
                return ToolResult.failure("not_supported", "keyboard shortcut API unavailable")
            keyup = 0x0002
            keybd_event(0x12, 0, 0, 0)
            keybd_event(0x09, 0, 0, 0)
            keybd_event(0x09, 0, keyup, 0)
            keybd_event(0x12, 0, keyup, 0)
            return ToolResult.success("switched")

        hwnd = int(api.GetForegroundWindow() or 0)
        if not hwnd:
            return ToolResult.failure("not_found", "no active window")
        if action == "maximize":
            api.ShowWindow(hwnd, 3)               # SW_MAXIMIZE
        elif action == "minimize":
            api.ShowWindow(hwnd, 6)               # SW_MINIMIZE
        elif action == "restore":
            api.ShowWindow(hwnd, 9)               # SW_RESTORE
        elif action == "close":
            ok, method = _request_window_close(api, hwnd)
            if not ok:
                return ToolResult.failure("close_not_confirmed",
                                          "Активное окно не подтвердило закрытие; возможно, оно заблокировано или ждёт ответа.",
                                          hwnd=hwnd)
            return ToolResult.success("window_closed" if method in {"wm_close", "system_close", "alt_f4"}
                                      else "close_requested_alt_f4" if method == "alt_f4_sent_unverified"
                                      else "close_requested", hwnd=hwnd, method=method)
        else:
            return ToolResult.failure("invalid_args", f"unknown window action: {action}")
        return ToolResult.success(action, hwnd=hwnd)
    except Exception as exc:  # noqa: BLE001
        return ToolResult.failure("tool_error", f"window action failed: {type(exc).__name__}: {exc}")


def _send_windows_keys(keys: list[str], api: object | None = None) -> bool:
    """Send key chords with a correctly sized Win32 INPUT structure and keybd_event fallback."""
    if sys.platform != "win32":
        return False
    if api is None and not winproc.desktop_allowed("send_keys"):
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = api or ctypes.windll.user32
        aliases = {"control": "ctrl", "ctl": "ctrl", "windows": "win", "meta": "win",
                   "escape": "esc", "return": "enter", "page_up": "pageup", "page_down": "pagedown"}
        normalized = [aliases.get(str(k).strip().casefold(), str(k).strip().casefold()) for k in keys]
        normalized = ["+" if key in {"plus", "плюс"} else "-" if key in {"minus", "минус"} else key
                      for key in normalized]
        if not normalized or len(normalized) > 5:
            return False
        modifiers = {"ctrl", "alt", "shift", "win"}
        vk = {
            "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
            "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20,
            "backspace": 0x08, "delete": 0x2E, "left": 0x25, "up": 0x26,
            "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23,
            "pageup": 0x21, "pagedown": 0x22, "insert": 0x2D,
            "-": 0xBD, "+": 0xBB, "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73,
            "f5": 0x74, "f6": 0x75, "f7": 0x76, "f8": 0x77, "f9": 0x78,
            "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
        }
        mods: list[int] = []
        main: list[int] = []
        for key in normalized:
            if key in modifiers:
                mods.append(vk[key])
            elif key in vk:
                main.append(vk[key])
            elif re.fullmatch(r"[a-z0-9]", key):
                main.append(ord(key.upper()))
            else:
                return False
        if not main or len(set(mods)) != len(mods):
            return False
        # The plus key is Shift+= on a standard US keyboard. Keep the chord intact.
        if " + " in normalized or "+" in normalized:
            if 0x10 not in mods:
                mods.append(0x10)

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]
        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]
        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]
        class INPUTUNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]
        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]
        def event(code: int, key_up: bool = False):
            return INPUT(type=1, ki=KEYBDINPUT(code, 0, 0x0002 if key_up else 0, 0, 0))

        inputs = [event(code) for code in mods]
        for code in main:
            inputs.extend((event(code), event(code, True)))
        inputs.extend(event(code, True) for code in reversed(mods))
        array = (INPUT * len(inputs))(*inputs)
        try:
            send_input = user32.SendInput
            try:
                send_input.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
                send_input.restype = wintypes.UINT
            except Exception:
                # Bound methods in test doubles do not expose ctypes signature attributes.
                pass
            sent = int(send_input(len(inputs), array, ctypes.sizeof(INPUT)))
            if sent == len(inputs):
                return True
        except Exception:
            pass

        # Fallback for drivers/hooks where SendInput is intercepted; always release modifiers.
        keybd_event = getattr(user32, "keybd_event", None)
        if keybd_event is None:
            return False
        try:
            keybd_event.argtypes = (wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t)
            keybd_event.restype = None
        except Exception:
            pass
        key_up = 0x0002
        for code in mods:
            keybd_event(code, 0, 0, 0)
        try:
            for code in main:
                keybd_event(code, 0, 0, 0)
                keybd_event(code, 0, key_up, 0)
        finally:
            for code in reversed(mods):
                keybd_event(code, 0, key_up, 0)
        return True
    except Exception:
        return False


def _send_windows_text(text: str, api: object | None = None) -> bool:
    """Unicode-ввод через KEYEVENTF_UNICODE; не использует shell или буфер обмена."""
    if sys.platform != "win32" or not text or len(text) > 2000:
        return False
    if api is None and not winproc.desktop_allowed("send_text"):
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = api or ctypes.windll.user32
        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]
        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]
        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]
        class INPUTUNION(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]
        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]
        units = text.encode("utf-16-le", errors="surrogatepass")
        inputs = []
        for i in range(0, len(units), 2):
            code_unit = int.from_bytes(units[i:i + 2], "little")
            inputs.append(INPUT(type=1, ki=KEYBDINPUT(0, code_unit, 0x0004, 0, 0)))
            inputs.append(INPUT(type=1, ki=KEYBDINPUT(0, code_unit, 0x0004 | 0x0002, 0, 0)))
        array = (INPUT * len(inputs))(*inputs)
        send_input = user32.SendInput
        try:
            send_input.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
            send_input.restype = wintypes.UINT
        except Exception:
            pass
        sent = send_input(len(inputs), array, ctypes.sizeof(INPUT))
        if int(sent) == len(inputs):
            return True
        # Fallback to the Win32 legacy keyboard API for hosts where SendInput is filtered.
        keybd_event = getattr(user32, "keybd_event", None)
        if keybd_event is None:
            return False
        try:
            keybd_event.argtypes = (wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t)
            keybd_event.restype = None
        except Exception:
            pass
        for i in range(0, len(units), 2):
            code_unit = int.from_bytes(units[i:i + 2], "little")
            keybd_event(0, code_unit, 0x0004, 0)
            keybd_event(0, code_unit, 0x0004 | 0x0002, 0)
        return True
    except Exception:
        return False


def _browser_is_foreground() -> bool:
    """Не отправляет Ctrl+L в случайное окно: проверяет имя foreground-процесса."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        import psutil
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = psutil.Process(pid.value).name().casefold()
        return name in {"chrome.exe", "chromium.exe", "msedge.exe", "firefox.exe", "opera.exe",
                        "opera_gx.exe", "brave.exe", "vivaldi.exe", "browser.exe", "yandex.exe",
                        "arc.exe", "waterfox.exe", "librewolf.exe", "thorium.exe", "zen.exe"}
    except Exception:
        return False


def _focus_browser_address(key_sender: Callable[[list[str]], bool]) -> str | None:
    """Try common browser address-bar shortcuts in order."""
    for shortcut in (["ctrl", "l"], ["alt", "d"], ["f6"]):
        try:
            if key_sender(list(shortcut)):
                time.sleep(0.06)
                return "+".join(shortcut)
        except Exception:
            continue
    return None


def _default_open_url(url: str) -> bool:
    """Production opener; browser launch is blocked under the hermetic test guard."""
    if not winproc.desktop_allowed(f"webbrowser.open({url})"):
        return False
    return webbrowser.open(url)


def _start_windows_uri(uri: str) -> bool:
    """Открывает только заранее заданный системный URI настроек Windows."""
    if sys.platform != "win32" or not winproc.desktop_allowed(f"startfile({uri})"):
        return False
    try:
        os.startfile(uri)  # type: ignore[attr-defined]
        return True
    except (AttributeError, OSError):
        return False


def _reveal_in_explorer(path: Path, popen: Callable[..., object] | None = None) -> bool:
    """Production reveal: select the saved file in Explorer. The helper process is reaped, not left detached."""
    if sys.platform != "win32":
        return False
    try:
        proc = (popen if popen is not None else winproc.default_popen())(
            ["explorer.exe", f"/select,{path}"], close_fds=True)
    except (OSError, ValueError):
        return False
    waiter = getattr(proc, "wait", None)
    if callable(waiter):
        try:
            waiter(timeout=5)                  # explorer /select возвращается сразу; код возврата 1 штатен
        except Exception:                      # noqa: BLE001 — TimeoutExpired и пр.: не блокируем ответ пользователю
            pass
    return True


def _capture_screenshot(region: str, home: Path | None = None,
                        working_directory: Callable[[], str | Path | None] | str | Path | None = None,
                        reveal: Callable[[Path], bool] | None = None) -> ToolResult:
    """Save a verified PNG under the configured Jarvis working directory.

    A dedicated Screenshots subfolder keeps the selected work folder tidy. If no custom
    working directory is configured, retain the discoverable Desktop fallback.
    """
    try:
        from datetime import datetime
        import mss
        import mss.tools
        configured = working_directory() if callable(working_directory) else working_directory
        if configured:
            base = Path(configured).expanduser()
            if not base.exists() or not base.is_dir():
                return ToolResult.failure("not_found", "configured working directory is unavailable")
            folder = base.resolve() / "Screenshots"
        else:
            folder = known_dir("desktop", home) / "JarvisAI Screenshots"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        output = (folder / f"JarvisAI_{stamp}.png").resolve()
        with mss.mss() as capture:
            if region == "window":
                if sys.platform != "win32":
                    return ToolResult.failure("not_supported", "active-window screenshot requires Windows")
                import ctypes
                hwnd = ctypes.windll.user32.GetForegroundWindow()
                rect = (ctypes.c_long * 4)()
                if not hwnd or not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return ToolResult.failure("not_found", "active window bounds unavailable")
                left, top, right, bottom = map(int, rect)
                if right <= left or bottom <= top:
                    return ToolResult.failure("not_found", "active window has empty bounds")
                monitor = {"left": left, "top": top, "width": right - left, "height": bottom - top}
            else:
                # mss monitor 0 captures the complete virtual desktop across all displays.
                monitor = capture.monitors[0]
            shot = capture.grab(monitor)
            mss.tools.to_png(shot.rgb, shot.size, output=str(output))
        if not output.is_file() or output.stat().st_size < 32:
            return ToolResult.failure("tool_error", "screenshot encoder returned without a saved file")
        with output.open("rb") as saved:
            if saved.read(8) != b"\x89PNG\r\n\x1a\n":
                return ToolResult.failure("tool_error", "screenshot is not a valid PNG file")
        # Reveal the saved file so the user can immediately see where it went.
        # ``reveal`` — точка внедрения: сохранение и показ файла разделены (тесты передают fake).
        try:
            revealed = bool((reveal or _reveal_in_explorer)(output))
        except Exception:                      # noqa: BLE001 — показ файла не должен ломать успешный скриншот
            revealed = False
        return ToolResult.success("screenshot_saved", path=str(output), folder=str(folder),
                                  size_bytes=output.stat().st_size, revealed=revealed)
    except Exception as exc:
        return ToolResult.failure("tool_error", f"screenshot failed: {type(exc).__name__}: {exc}")


def _default_volume_control(action: str, value: int | bool | None = None) -> ToolResult:
    if sys.platform != "win32":
        return ToolResult.failure("not_supported", "volume control requires Windows")
    if action != "get" and not winproc.desktop_allowed(f"volume({action})"):
        return ToolResult.failure("not_supported", "volume control blocked by test guard")
    try:
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        device = AudioUtilities.GetSpeakers()
        try:
            volume = device.EndpointVolume
        except Exception:
            interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))
        if action == "get":
            return ToolResult.success("volume", level=round(float(volume.GetMasterVolumeLevelScalar()) * 100))
        if action == "set":
            level = max(0, min(100, int(value)))
            volume.SetMasterVolumeLevelScalar(level / 100.0, None)
            return ToolResult.success("volume_set", level=level)
        if action == "change":
            current = float(volume.GetMasterVolumeLevelScalar()) * 100
            level = max(0, min(100, round(current + int(value))))
            volume.SetMasterVolumeLevelScalar(level / 100.0, None)
            return ToolResult.success("volume_set", level=level)
        if action == "mute":
            volume.SetMute(bool(value), None)
            return ToolResult.success("muted" if value else "unmuted", muted=bool(value))
        return ToolResult.failure("invalid_args", "unknown volume operation")
    except Exception as exc:
        return ToolResult.failure("not_supported", f"Windows audio endpoint unavailable: {type(exc).__name__}")



def _default_power_scheduler(action: str, runner: "winproc.ProcessRunner | None" = None) -> ToolResult:
    """Windows power actions. Shutdown/restart use a cancellable 15-second countdown."""
    if sys.platform != "win32":
        return ToolResult.failure("not_supported", "Управление питанием поддерживается только в Windows")
    if action in {"shutdown", "restart"}:
        system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        candidates = (system_root / "System32" / "shutdown.exe",)
        executable = next((p for p in candidates if p.is_file()), None) or shutil.which("shutdown.exe")
        if not executable:
            return ToolResult.failure("not_found", "Не удалось найти системную shutdown.exe")
        switch = "/s" if action == "shutdown" else "/r"
        command = [str(executable), switch, "/t", "15", "/c", "JarvisAI power action"]
        completed = winproc.run_captured(runner, command, timeout=5)
        if completed.error is not None or completed.timed_out:
            return ToolResult.failure("tool_error", f"Не удалось запланировать действие питания: "
                                                    f"{completed.error or 'timeout'}")
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()[:300]
            return ToolResult.failure("tool_error", detail or f"shutdown.exe завершилась с кодом {completed.returncode}")
        return ToolResult.success("power_scheduled", action=action, delay_seconds=15,
                                  cancel_command="shutdown /a")
    if action in {"sleep", "lock"} and not winproc.desktop_allowed(f"power({action})"):
        return ToolResult.failure("not_supported", "power action blocked by test guard")
    if action == "sleep":
        try:
            import ctypes
            api = ctypes.WinDLL("powrprof", use_last_error=True)
            suspend = api.SetSuspendState
            suspend.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ubyte]
            suspend.restype = ctypes.c_ubyte
            if not suspend(0, 0, 0):
                return ToolResult.failure("tool_error", "Windows не смогла перевести компьютер в сон")
            return ToolResult.success("power_sleep")
        except Exception as exc:
            return ToolResult.failure("not_supported", f"Режим сна недоступен: {type(exc).__name__}")
    if action == "lock":
        try:
            import ctypes
            api = ctypes.WinDLL("user32", use_last_error=True)
            lock = api.LockWorkStation
            lock.argtypes = []
            lock.restype = ctypes.c_int
            if not lock():
                return ToolResult.failure("tool_error", "Windows не смогла заблокировать рабочую станцию")
            return ToolResult.success("screen_locked")
        except Exception as exc:
            return ToolResult.failure("not_supported", f"Блокировка экрана недоступна: {type(exc).__name__}")
    return ToolResult.failure("invalid_args", "Неизвестное действие питания")

def _default_file_opener(editor: str, path: Path) -> str:
    """Открыть существующий файл в названном редакторе: «ok» | «not_found» | «unsupported».

    Редактор ищется в каталоге установленных приложений; запускается только .exe без shell. Пакетные (MSIX)
    приложения не умеют принимать путь так — вместо запуска «чего-нибудь другого» возвращаем unsupported.
    """
    from jarvisai.apps.launcher import safe_exe_path
    from jarvisai.apps.runtime import default_app_catalog
    if sys.platform != "win32":
        return "unsupported"
    if editor == "notepad":
        exe = "notepad.exe"
    else:
        names = _APP_SEARCH_NAMES.get(editor, (editor,))
        res = default_app_catalog().resolve(names[0], names[1:])
        if res.status != "found" or res.entry is None:
            return "not_found"
        exe = res.entry.exe_path()
        if not safe_exe_path(exe):
            return "unsupported"
    winproc.default_popen()([exe, str(path)], close_fds=True)
    return "ok"


def register_builtin(reg: ToolRegistry, policy: PathPolicy | None = None,
                     opener: Callable[[str], bool] | None = None,
                     home: Path | None = None, search_roots: list[Path] | None = None,
                     app_launcher: Callable[[str], bool] | None = None, window_api: object | None = None,
                     window_manager: object | None = None,
                     keyboard_sender: Callable[[list[str]], bool] | None = None,
                     text_sender: Callable[[str], bool] | None = None,
                     browser_check: Callable[[], bool] | None = None,
                     volume_control: Callable[[str, int | bool | None], ToolResult] | None = None,
                     settings_opener: Callable[[str], bool] | None = None,
                     screenshotter: Callable[[str], ToolResult] | None = None,
                     working_directory: Callable[[], str | Path | None] | str | Path | None = None,
                     app_closer: Callable[[str | None], ToolResult] | None = None,
                     performance_opener: Callable[[], ToolResult] | None = None,
                     ui_automation: object | None = None,
                     jarvis_ui: Callable[[str, str], ToolResult] | None = None,
                     weather_default_location: Callable[[], str] | str | None = None,
                     weather_provider: object | None = None,
                     elevated_app_launcher: Callable[[str], bool] | None = None,
                     power_scheduler: Callable[[str], ToolResult] | None = None,
                     screenshot_reveal: Callable[[Path], bool] | None = None,
                     gpu_probe: Callable[[], dict[str, object]] | None = None,
                     file_opener: Callable[[str, Path], str] | None = None,
                     advanced_task: Callable[[str], ToolResult] | None = None,
                     browser_url_launcher: Callable[[str, str], ToolResult] | None = None,
                     media_sender: Callable[[int], bool] | None = None,
                     web_lookup: Callable | None = None,
                     assistant_tier: Callable | None = None,
                     browser_task_cancelled: Callable[[], bool] | None = None,
                     timers=None) -> None:
    policy = policy or PathPolicy()
    opener = opener or _default_open_url
    def current_working_directory() -> Path:
        configured = working_directory() if callable(working_directory) else working_directory
        base = Path(configured).expanduser() if configured else (home or Path.home()).expanduser()
        if not base.exists() or not base.is_dir():
            raise FileNotFoundError(str(base))
        return base.resolve()

    def directory_for(location: str) -> Path:
        if str(location).strip().casefold() in {"working", "work", "рабочая", "рабочая папка", "по умолчанию"}:
            return current_working_directory()
        return known_dir(str(location), home)

    def app_window_manager():
        # Mocked launchers are intentionally headless: keep their historical
        # contract instead of requiring a real desktop in unit tests.
        if app_launcher is not None:
            return None
        if window_manager is not None:
            return window_manager
        if sys.platform != "win32":
            return None
        from jarvisai.winctl.manager import default_window_manager
        return default_window_manager()

    def focus_app_window(manager, app: str, *, wait: bool = False):
        """Focus a verified application, tolerating a bounded activation delay.

        Windows can expose the new window before its input queue is ready.
        The old implementation stopped on the first ``focus_denied`` even for
        ``wait=True``. Never count merely being topmost as keyboard focus.
        """
        if manager is None or not callable(getattr(manager, "act", None)):
            return "unsupported", None
        # Give a cold launch time to create a usable window, separately from
        # the manager's own short verification of a window already found.
        attempts = 30 if wait else 1
        deadline = time.monotonic() + 6.0 if wait else None
        denied = 0
        for attempt in range(attempts):
            outcome = manager.act("focus", app)
            code = getattr(outcome, "code", "") or "not_found"
            if getattr(outcome, "ok", False):
                return "focused", outcome
            if code not in {"focus_denied", "not_found", "gone"} or (
                deadline is not None and time.monotonic() >= deadline
            ):
                return code, outcome
            if code == "focus_denied":
                denied += 1
                # Retry at most once after a focus denial (each manager call
                # already waits for the actual foreground HWND transition).
                if not wait or denied >= 2:
                    return code, outcome
                time.sleep(0.3)
                continue
            if not wait or attempt == attempts - 1:
                return code or "not_found", outcome
            time.sleep(0.2)
        return "not_found", None

    def observe_app_activation(manager, app: str) -> tuple[bool, dict[str, object]]:
        """Use the same foreground observation to decide and to report failure."""
        data: dict[str, object] = {}
        api = getattr(manager, "api", None)
        getter = getattr(api, "get_foreground_info", None)
        match = getattr(manager, "match_foreground", None)
        actual = None
        if callable(getter):
            try:
                actual = getter()
            except (OSError, ValueError, TypeError):
                actual = None
                log.debug("foreground observation failed", exc_info=True)
            if actual is not None:
                if callable(match) and match(app, actual) is not None:
                    return True, {}
                data["active_title"] = str(actual.title)[:150]
                data["active_process"] = str(actual.process)[:120]
                data["active_pid"] = actual.pid
                data["active_hwnd"] = actual.hwnd
        elif callable(check := getattr(manager, "foreground_window", None)) and check(app) is not None:
            return True, {}

        verify_visible = getattr(manager, "visible_window", None)
        surface = verify_visible(app, observed=actual) if callable(verify_visible) else None
        from jarvisai.winctl.api import WindowInfo
        if isinstance(surface, WindowInfo):
            data["open_window"] = {"hwnd": surface.hwnd, "pid": surface.pid, "title": surface.title}
        list_windows = getattr(manager, "list_windows", None)
        if callable(list_windows):
            try:
                candidates = list_windows(app)
                data["target_windows"] = [
                    {"title": str(w.title)[:150], "pid": int(w.pid),
                     "process": str(w.process)[:120], "foreground": bool(w.foreground)}
                    for w in candidates[:4]
                ]
            except (OSError, ValueError, TypeError):
                log.debug("matching window diagnostics failed", exc_info=True)
        return False, data

    def focus_failure_message(base: str, details: dict[str, object]) -> str:
        title = details.get("active_title")
        proc = details.get("active_process")
        if title:
            return f"{base} Windows считает активным окно «{title}» ({proc or 'неизвестный процесс'})."
        return base

    def open_app(name: str | None, elevated: bool = False) -> ToolResult:
        if not isinstance(name, str) or not name.strip():
            return ToolResult.failure("invalid_args", "application name is empty")
        app = name.strip().casefold()
        if not isinstance(elevated, bool):
            return ToolResult.failure("invalid_args", "elevated must be a boolean")
        if app in {"browser", "web browser", "браузер", "интернет"}:
            if elevated:
                return ToolResult.failure("not_supported", "The default browser is launched through Windows URL activation; elevation is not supported for this action")
            # about:blank delegates to the installed system-default browser, without opening a branded site.
            try:
                opened = bool(opener("about:blank"))
            except Exception as exc:
                return ToolResult.failure("tool_error", f"browser launch failed: {type(exc).__name__}: {exc}")
            return (ToolResult.success("opened", app="browser", target="default_browser") if opened
                    else ToolResult.failure("tool_error", "default browser did not accept the request"))
        manager = app_window_manager()
        # "Open X" means "show X" when X already has a window. Avoid launching
        # a second copy or silently succeeding while it stays in the background.
        # An elevated request always goes through UAC, never just focuses an
        # existing (possibly non-elevated) instance.
        if not elevated:
            focus_state, focus_result = focus_app_window(manager, app)
            if focus_state == "focused":
                return ToolResult.success("opened", app=app, already_running=True, foreground=True)
            if focus_state == "focus_denied":
                # A tray UI can appear before it actually receives keyboard
                # focus. Recheck once, still requiring a real foreground HWND.
                time.sleep(0.3)
                focus_state, focus_result = focus_app_window(manager, app)
                if focus_state == "focused":
                    return ToolResult.success("opened", app=app, already_running=True, foreground=True)
            if focus_state == "ambiguous":
                return ToolResult.failure("ambiguous", "Найдено несколько окон приложения.", app=app,
                                          candidates=list(getattr(focus_result, "candidates", ())))
            if focus_state in {"focus_denied", "access_denied"}:
                # Do not relaunch an existing application to bypass Windows
                # foreground rules, and never equate z-order with focus.
                confirmed, details = observe_app_activation(manager, app)
                if confirmed:
                    return ToolResult.success("opened", app=app, already_running=True, foreground=True)
                return ToolResult.failure(
                    "focus_unconfirmed", focus_failure_message(
                        f"Windows не подтвердила активацию приложения «{app[:100]}».", details),
                    app=app, already_running=True, focus_reason=focus_state, **details)
        try:
            if elevated:
                if elevated_app_launcher is not None:
                    opened = bool(elevated_app_launcher(app))
                elif app_launcher is None:
                    opened = bool(_launch_windows_app(app, elevated=True))
                else:
                    return ToolResult.failure("not_supported", "The configured application launcher does not support UAC elevation")
            else:
                opened = bool((app_launcher or _launch_windows_app)(app))
        except AmbiguousApp as exc:
            return ToolResult.failure("ambiguous", "several applications match", app=app,
                                      candidates=list(exc.candidates), slot="app")
        except AppLaunchFailed as exc:
            return ToolResult.failure("launch_failed", f"application did not start: {exc}", app=app)
        except Exception as exc:
            return ToolResult.failure("tool_error", f"app launch failed: {type(exc).__name__}: {exc}")
        if not opened and app in {"spotify", "yandex_music"}:
            fallback_url = "https://open.spotify.com/" if app == "spotify" else "https://music.yandex.ru/"
            try:
                opened = bool(opener(fallback_url))
            except Exception:
                opened = False
            if opened:
                return ToolResult.success("opened", app=app, via="web")
        if not opened:
            if elevated:
                return ToolResult.failure("elevation_denied_or_unavailable",
                                          "Windows did not start the application with administrator privileges. UAC may have been declined, or the app may not support elevation.")
            return ToolResult.failure("not_found", name)
        if manager is not None:
            focus_state, focus_result = focus_app_window(manager, app, wait=True)
            if focus_state == "ambiguous":
                return ToolResult.failure("ambiguous", "Найдено несколько окон приложения.", app=app,
                                          candidates=list(getattr(focus_result, "candidates", ())))
            if focus_state != "focused":
                confirmed, details = observe_app_activation(manager, app)
                if confirmed:
                    return ToolResult.success("opened", app=app, elevated=bool(elevated), foreground=True)
                log.info("App activation unconfirmed: target=%r reason=%s foreground_process=%r foreground_pid=%s",
                         app, focus_state, details.get("active_process"), details.get("active_pid"))
                return ToolResult.failure(
                    "focus_unconfirmed", focus_failure_message(
                        f"Для приложения «{app[:100]}» запрос запуска отправлен, но его окно не подтверждено.",
                        details),
                    app=app, launched=True, focus_reason=focus_state, **details)
            return ToolResult.success("opened", app=app, elevated=bool(elevated), foreground=True)
        return ToolResult.success("opened", app=app, elevated=bool(elevated))

    close_app_handler = app_closer or (lambda name: _close_named_app(name, window_api, window_manager=window_manager))

    def close_app(name: str | None = None) -> ToolResult:
        if name is not None and not isinstance(name, str):
            return ToolResult.failure("invalid_args", "application name must be text")
        try:
            return close_app_handler(name)
        except Exception as exc:
            return ToolResult.failure("tool_error", f"app close failed: {type(exc).__name__}")

    def open_url(url: str) -> ToolResult:
        url = browser_url(url, allow_bare=False)
        if not url:
            return ToolResult.failure("invalid_args", "only http(s) links")
        return ToolResult.success("opened", url=url) if opener(url) else ToolResult.failure("tool_error", "no browser")

    def open_requested_website(url: str, browser: str = "") -> ToolResult:
        result = open_in_browser(url, browser) if browser else open_url(url)
        if (result.ok and native_ui and not integration_unavailable("browser.open_url")
                and assistant_tier is not None and pro_browser_access()
                and (browser_url_launcher is None if browser else opener is _default_open_url)):
            verified = ui_backend_call("browser_destination", url=url, browser=browser)
            return ToolResult.success(result.message, **{**result.data, "verified": verified.ok})
        return result

    def web_search_results(query: str) -> ToolResult:
        from jarvisai.tools.web_results import RESULT_LIMIT, WebResult, public_destination, search_public_web

        query = query.strip()
        if not 0 < len(query) <= 300:
            return ToolResult.failure("invalid_args")
        try:
            observed = (web_lookup or search_public_web)(query)
        except (OSError, ValueError):
            return ToolResult.failure("web_results_unavailable")
        entries = [{"title": item.title[:160], "url": item.url, "host": item.host}
                   for item in observed[:RESULT_LIMIT] if isinstance(item, WebResult) and public_destination(item.url)]
        if not entries:
            return ToolResult.failure("web_results_empty")
        return ToolResult.success("web_results", entries=entries, query=query)

    def follow_result(url: str, title: str = "", browser: str = "") -> ToolResult:
        from jarvisai.tools.web_results import public_destination
        if not public_destination(url):
            return ToolResult.failure("invalid_args")
        opened = open_in_browser(url, browser) if browser else open_url(url)
        if not opened.ok:
            return opened
        verified = False
        if opened.data.get("verified") is True:
            verified = True
        elif native_ui and opener is _default_open_url:
            verified = ui_backend_call("browser_destination", url=url, browser=browser).ok
        return ToolResult.success("web_destination_sent", host=urlparse(url).hostname or "",
                                  url=url, title=title, address_verified=verified, page_verified=verified)

    def lookup_site(name: str, browser: str = "") -> ToolResult:
        from jarvisai.tools.web_results import WebResult, choose_site
        search_result = web_search_results(name)
        if not search_result.ok:
            return search_result
        rows = search_result.data["entries"]
        found = choose_site(name, [WebResult(row["title"], row["url"]) for row in rows])
        if found is None:
            return ToolResult.failure("web_site_ambiguous", entries=[dict(row, browser=browser) for row in rows])
        return follow_result(found.url, found.title, browser)

    key_sender = keyboard_sender or _send_windows_keys
    char_sender = text_sender or _send_windows_text
    is_browser = browser_check or _browser_is_foreground
    # In-memory, per-Jarvis-instance ordering of *observed* search results.
    # Never invent a YouTube playlist or reuse a queue in a different browser.
    youtube_results: dict[str, object] = {}
    set_volume = volume_control or _default_volume_control
    settings_open = settings_opener or (lambda uri: bool(os.name == "nt" and _start_windows_uri(uri)))
    # Pass the configured callback itself: a callback returning None means no custom
    # directory is selected and should retain the Desktop fallback in _capture_screenshot.
    take_screenshot = screenshotter or (lambda region: _capture_screenshot(region, home, working_directory,
                                                                           screenshot_reveal))

    def type_text(text: str) -> ToolResult:
        value = str(text)
        if not value or len(value) > 2000:
            return ToolResult.failure("invalid_args", "text must contain 1..2000 characters")
        return ToolResult.success("typed", characters=len(value)) if char_sender(value) else ToolResult.failure(
            "not_supported", "Unicode keyboard input is unavailable")

    def ensure_browser() -> ToolResult | None:
        if is_browser():
            return None
        manager = window_manager
        if manager is None:
            from jarvisai.winctl.manager import default_window_manager
            manager = default_window_manager()
        result = _window_result(manager.act("focus", "browser"), "browser")
        if not result.ok:
            return result
        if not is_browser():
            return ToolResult.failure("focus_denied", "The browser did not become foreground")
        return None

    def press_keys(keys: list[str], target: str = "") -> ToolResult:
        if not isinstance(keys, list) or not keys:
            return ToolResult.failure("invalid_args", "key list is empty or invalid")
        if target not in ("", "browser"):
            return ToolResult.failure("invalid_args", "unsupported keyboard target")
        if target == "browser":
            error = ensure_browser()
            if error is not None:
                return error
        if not key_sender(keys):
            return ToolResult.failure("tool_error", "Windows did not accept the key combination; check app privilege level and keyboard focus")
        return ToolResult.success("keys_sent", keys=keys)

    def open_in_browser(url: str, browser: str) -> ToolResult:
        """Open an http(s) URL in the explicitly requested installed browser.

        Never silently fall back to the system default when a browser was named.
        """
        from jarvisai.tools.desktop_media import launch_browser_url
        return ((browser_url_launcher or launch_browser_url)(browser, url))

    def pro_browser_access() -> bool:
        from jarvisai.licensing.tiers import Tier
        return assistant_tier is None or assistant_tier() in (Tier.PRO, Tier.MAX)

    def browser_task_active() -> bool:
        return pro_browser_access() and not (browser_task_cancelled and browser_task_cancelled())

    def browser_processes(browser: str = "") -> set[str]:
        from jarvisai.tools.desktop_media import _BROWSER_EXE
        processes = (set(_BROWSER_EXE.get(browser, ())) if browser else
                     {process for group in _BROWSER_EXE.values() for process in group})
        if browser in ("", "yandex_browser"):
            processes.add("yandex.exe")
        return processes

    def observe_browser(manager, browser: str = ""):
        processes = browser_processes(browser)

        def foreground():
            if not browser_task_active():
                return None
            return browser_foreground(manager, processes, browser)
        return foreground

    def browser_foreground(manager, processes: set[str], browser: str = ""):
        # The selected top-level browsing window can be missing from filtered
        # enumeration. Use the same source as application focus when available.
        check = getattr(manager, "foreground_window", None)
        if browser and callable(check):
            active = check(browser)
            if active is not None and active.process.casefold() in processes:
                return active.hwnd, active.pid
        active = next((w for w in manager.list_windows()
                       if w.foreground and w.process.casefold() in processes), None)
        return (active.hwnd, active.pid) if active else None

    def navigate_in_browser(url: str, browser: str, *, expected_window: tuple[int, int] | None = None) -> ToolResult:
        """Navigate within the current tab of the selected browser."""
        from jarvisai.agent.nlu.interaction import BROWSERS
        from jarvisai.tools.desktop_media import _BROWSER_EXE, safe_url
        if not safe_url(url):
            return ToolResult.failure("invalid_args", "Разрешены только безопасные http(s)-адреса.")
        if browser not in BROWSERS:
            return ToolResult.failure("not_supported", "Неизвестный браузер.")
        manager = window_manager
        if manager is None:
            from jarvisai.winctl.manager import default_window_manager
            manager = default_window_manager()
        expected = {name.casefold() for name in _BROWSER_EXE[browser]}
        if browser == "yandex_browser":
            expected.add("yandex.exe")

        def selected_foreground():
            return browser_foreground(manager, expected, browser)

        window = selected_foreground()
        if expected_window is not None and window != expected_window:
            return ToolResult.failure("focus_denied", "Во время перехода сменилось активное окно браузера.")
        if window is None:
            focus = _window_result(manager.act("focus", browser), browser)
            if not focus.ok:
                return focus
            window = selected_foreground()
        if window is None or not is_browser():
            return ToolResult.failure("focus_denied", "Не удалось подтвердить активное окно выбранного браузера.")
        # Keyboard input is scoped to the original HWND and PID.
        def original_window():
            return window if selected_foreground() == window else None

        from jarvisai.ui_automation.integrations import _youtube_parts
        path, params = _youtube_parts(url)
        queries = params.get("search_query", ())
        can_verify = callable(getattr(type(ui_automation), "wait_for_browser_url", None))
        if native_ui and sys.platform != "win32":
            can_verify = False
        if path == "/results" and len(queries) == 1 and can_verify:
            return ui_backend_call("search_youtube", query=queries[0], url=url,
                                   foreground=original_window, send_keys=key_sender, send_text=char_sender)

        result = browser_address(url, submit=True, still_target=lambda: original_window() is not None)
        if not result.ok:
            return result
        if not can_verify:
            return ToolResult.success("browser_navigation_requested", browser=browser, url=url, verified=False)
        return ui_backend_call("wait_for_browser_url", url=url, foreground=original_window, timeout=8.0)

    def media_control(action: str) -> ToolResult:
        """Prefer the foreground web player for PRO. Keep the system keys for other apps."""
        from jarvisai.tools.desktop_media import send_media_key
        if (assistant_tier is not None and pro_browser_access() and is_browser() and action != "toggle"):
            result = browser_video_control(action)
            if result.ok:
                return ToolResult.success(result.message, **{**result.data, "browser_player": True})
            return result
        return send_media_key(action, sender=media_sender)

    def browser_video_control(action: str, browser: str = "", site: str = "") -> ToolResult:
        """Act on the verified tab, with the observed YouTube queue as a fallback."""
        from jarvisai.agent.nlu.interaction import BROWSERS
        from jarvisai.licensing.tiers import Tier
        if not pro_browser_access():
            return ToolResult.failure("plan_required", required_plan=Tier.PRO.value)
        if action not in {"play", "pause", "stop", "next", "previous", "mute", "unmute", "fullscreen",
                          "exit_fullscreen", "scroll_up", "scroll_down"}:
            return ToolResult.failure("invalid_args", "Неизвестная команда видео.")
        manager = window_manager
        if manager is None:
            from jarvisai.winctl.manager import default_window_manager
            manager = default_window_manager()
        if browser:
            if browser not in BROWSERS:
                return ToolResult.failure("not_supported", "Неизвестный браузер.")
            focus = _window_result(manager.act("focus", browser), browser)
            if not focus.ok:
                return focus
        if not is_browser():
            if assistant_tier is not None and not browser and native_ui and not integration_unavailable("browser.video_control"):
                if (error := ensure_browser()) is not None:
                    return error
            else:
                return ToolResult.failure("not_found", "Нет активного окна браузера. Открой браузер или уточни его имя.")
        # UIA actions are just as sensitive to the selected-browser identity as
        # keyboard shortcuts; validate the foreground process before either.
        if browser:
            try:
                windows = manager.list_windows(None)
                active = next((w for w in windows if w.foreground), None)
                from jarvisai.apps.known import PROCESS_HINTS
                expected = {p.casefold() for p in PROCESS_HINTS.get(browser, ())}
                observed = str(active.process).casefold() if active else ""
                if not expected or observed not in expected:
                    return ToolResult.failure("focus_denied", "Не удалось подтвердить выбранный браузер.")
            except Exception:
                return ToolResult.failure("focus_denied", "Не удалось проверить активное окно браузера.")
        if action.startswith("scroll_"):
            if not browser_task_active():
                return ToolResult.failure("browser_context_changed")
            key = "pagedown" if action == "scroll_down" else "pageup"
            if not key_sender([key]):
                return ToolResult.failure("tool_error", "Прокрутка не отправлена в браузер.")
            return ToolResult.success("browser_scroll_key_sent_unverified", action=action, verified=False)
        from jarvisai.ui_automation.integrations import _video_id, _youtube_parts

        active = None
        generic_result = None
        modern_media = callable(getattr(type(ui_automation), "control_browser_media", None))
        if modern_media:
            foreground = observe_browser(manager, browser)
            expected_url = ""
            if site:
                from jarvisai.agent.nlu.slots import site_url
                observed = ui_backend_call("active_browser_page", foreground=foreground)
                if not observed.ok:
                    return observed
                actual = str(observed.data.get("url", ""))
                expected_url = site_url(site) or ""
                if not expected_url:
                    host = (urlparse(actual).hostname or "").removeprefix("www.")
                    key = lambda value: re.sub(r"[^\w]", "", value.casefold())
                    if key(host.split(".")[0]) != key(site):
                        return ToolResult.failure("browser_site_mismatch")
                    expected_url = actual
                if not same_site(expected_url, actual):
                    return ToolResult.failure("browser_site_mismatch")
            if action in {"next", "previous"} and youtube_results.get("urls") and not site:
                active = ui_backend_call("youtube_active_url")
            queue = youtube_results.get("urls", ())
            active_id = _video_id(str(active.data.get("url", ""))) if active is not None and active.ok else None
            prefer_queue = bool(active_id and any(_video_id(url) == active_id for url in queue))
            if not prefer_queue:
                generic_result = ui_backend_call("control_browser_media", foreground=foreground,
                                                 action=action, expected_url=expected_url)
                if (generic_result.ok or site or action not in {"next", "previous"} or
                        generic_result.error_code != "browser_media_control_missing"):
                    return generic_result
        elif site:
            return ToolResult.failure("browser_page_unconfirmed")

        if action in {"next", "previous"}:
            if active is None:
                active = ui_backend_call("youtube_active_url")
            if not active.ok:
                if generic_result is not None:
                    return generic_result
                return ToolResult.failure(
                    "media_context_unconfirmed", "Не могу подтвердить, какое видео открыто в активной вкладке YouTube. "
                    "Переключись на страницу ролика и повтори команду.")
            current_url = str(active.data.get("url", ""))
            current_id = _video_id(current_url)
            if current_id is None:
                return ToolResult.failure("media_context_unconfirmed", "Сейчас открыта не страница просмотра YouTube.")
            current_window = (active.data.get("hwnd"), active.data.get("pid"))
            queue = youtube_results.get("urls", ())
            queue_browser = youtube_results.get("browser", "")
            queue_window = youtube_results.get("window")
            if (isinstance(queue, tuple) and current_id in [ _video_id(url) for url in queue ]
                    and (not browser or browser == queue_browser)
                    and (queue_window is None or tuple(queue_window) == current_window)):
                current_index = next(i for i, url in enumerate(queue) if _video_id(url) == current_id)
                next_index = current_index + (1 if action == "next" else -1)
                if not 0 <= next_index < len(queue):
                    return ToolResult.failure("media_queue_end", "В найденных результатах больше нет видео в этом направлении.")
                target_url = queue[next_index]
                selected_browser = str(queue_browser)
                if not selected_browser:
                    return ToolResult.failure("media_context_unconfirmed", "Неизвестен браузер исходного поиска.")
                moved = navigate_in_browser(target_url, selected_browser)
                if not moved.ok:
                    return moved
                deadline = time.monotonic() + 5.0
                delay = 0.10
                while True:
                    checked = ui_backend_call("youtube_active_url")
                    if (checked.ok and _video_id(str(checked.data.get("url", ""))) == _video_id(target_url)
                            and (checked.data.get("hwnd"), checked.data.get("pid")) == current_window):
                        return ToolResult.success("youtube_next_search_result_opened", url=target_url,
                                                  action=action, verified=False,
                                                  page_verified=True, playback_verified=False,
                                                  source="search_results")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return ToolResult.failure("media_open_unconfirmed", "Не удалось подтвердить переключение на следующий результат YouTube.", url=target_url)
                    time.sleep(min(remaining, delay))
                    delay = min(0.45, delay * 1.6)

            # YouTube's global Shift+N may select an unrelated recommendation.
            # Permit it only within an explicitly identified playlist, and
            # verify the list and index of the destination afterwards.
            path, params = _youtube_parts(current_url)
            playlist = params.get("list", [])
            indexes = params.get("index", [])
            if not (path == "/watch" and len(playlist) == 1 and len(indexes) == 1
                    and indexes[0].isdigit()):
                return ToolResult.failure(
                    "media_queue_unavailable", "Для следующего видео нет проверенной очереди. "
                    "Сначала найди ролики через JarvisAI либо открой плейлист YouTube.")
            target_index = int(indexes[0]) + (1 if action == "next" else -1)
            if target_index < 1:
                return ToolResult.failure("media_queue_end", "Это первый ролик плейлиста.")
            shortcut = ["shift", "n"] if action == "next" else ["shift", "p"]
            if not key_sender(shortcut):
                return ToolResult.failure("tool_error", "YouTube не принял команду перехода.")
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                checked = ui_backend_call("youtube_active_url")
                if checked.ok and (checked.data.get("hwnd"), checked.data.get("pid")) == current_window:
                    changed = str(checked.data.get("url", ""))
                    new_path, new_params = _youtube_parts(changed)
                    if (new_path == "/watch" and _video_id(changed) != current_id
                            and new_params.get("list") == playlist
                            and new_params.get("index") == [str(target_index)]):
                        return ToolResult.success("youtube_playlist_advanced", url=changed,
                                                  action=action, page_verified=True, verified=False,
                                                  playback_verified=False, source="playlist")
                time.sleep(0.22)
            return ToolResult.failure("media_open_unconfirmed", "YouTube не подтвердил переход к соседнему ролику плейлиста.")
        labels = {
            "play": ("Play", "Воспроизвести", "Смотреть", "Play video"),
            "pause": ("Pause", "Приостановить", "Пауза", "Pause video"),
        }
        for label in labels.get(action, ()):
            result = ui_backend_call("invoke", element=label, control_type="button")
            if result.ok:
                return ToolResult.success("video_control_invoked", action=action,
                                          element=label, verified=False,
                                          note="UI Automation подтвердила нажатие, но не состояние воспроизведения")
            if result.error_code not in {"not_found", "ui_unconfirmed", "not_supported", "dependency_missing"}:
                return result
        return ToolResult.failure("browser_media_control_missing")

    def browser_page_search(query: str, submit: bool = True, site: str = "") -> ToolResult:
        from jarvisai.agent.nlu.slots import site_url
        from jarvisai.licensing.tiers import Tier
        from jarvisai.web_address import SEARCH_HOME

        if not pro_browser_access():
            return ToolResult.failure("plan_required", required_plan=Tier.PRO.value)
        if integration_unavailable("browser.page_search"):
            return ToolResult.failure("integration_windows_required")
        if not 0 < len(query.strip()) <= 500 or not query.isprintable() or len(site) > 200:
            return ToolResult.failure("invalid_args")

        foreground = observe_browser(integration_windows())
        expected_url = ""
        if site:
            expected_url = SEARCH_HOME.get(site.casefold()) or site_url(site) or ""
            if expected_url:
                active = ui_backend_call("active_browser_page", foreground=foreground)
                actual = str(active.data.get("url", ""))
                if not active.ok or not same_site(expected_url, actual):
                    opened = open_url(expected_url)
                    if not opened.ok:
                        return opened
            else:
                opened = lookup_site(site)
                if not opened.ok:
                    return opened
                expected_url = str(opened.data.get("url", ""))
        elif not is_browser() and (error := ensure_browser()) is not None:
            return error

        return ui_backend_call("enter_browser_search", foreground=foreground, query=query, submit=submit,
                               expected_url=expected_url, send_keys=key_sender, send_text=char_sender)

    def browser_address(text: str, submit: bool = False, *,
                        still_target: Callable[[], bool] | None = None) -> ToolResult:
        value = str(text).strip()
        if not value or len(value) > 1000:
            return ToolResult.failure("invalid_args", "address text must contain 1..1000 characters")
        if not is_browser():
            return ToolResult.failure("not_found", "Сначала открой браузер и сделай его активным")

        def target_unchanged() -> bool:
            return still_target is None or still_target()

        def send_to_target(keys: list[str]) -> bool:
            return target_unchanged() and key_sender(keys)

        focus_changed = ToolResult.failure("focus_denied", "Активное окно браузера сменилось во время ввода.")
        focus_method = _focus_browser_address(send_to_target)
        if not target_unchanged():
            return focus_changed
        if not focus_method:
            return ToolResult.failure("tool_error", "не удалось сфокусировать адресную строку (Ctrl+L, Alt+D, F6); проверь одинаковый уровень прав Jarvis и браузера")
        time.sleep(0.04)
        if not target_unchanged():
            return focus_changed
        if not char_sender(value):
            return ToolResult.failure("tool_error", "не удалось ввести текст в адресную строку")
        if submit and not send_to_target(["enter"]):
            if not target_unchanged():
                return focus_changed
            return ToolResult.failure("tool_error", "текст введён, но Enter отправить не удалось")
        return ToolResult.success("address_entered", submitted=bool(submit))

    def search(query: str, engine: str = "google") -> ToolResult:
        q = query.strip()[:500]
        if not q:
            return ToolResult.failure("invalid_args", "empty query")
        search_url = SEARCH_URLS[engine] + quote_plus(q)
        # When a browser is already focused, type the search URL into its real address bar.
        # Otherwise open the search results in the system default browser.
        try:
            from jarvisai.licensing.tiers import Tier
            if ((assistant_tier is None or assistant_tier() != Tier.FREE)
                    and is_browser() and _focus_browser_address(key_sender) and char_sender(search_url)
                    and key_sender(["enter"])):
                return ToolResult.success("searched_in_browser", engine=engine, query=q,
                                           url=search_url, via="active_browser")
        except Exception:
            pass
        result = open_url(search_url)
        if not result.ok:
            return result
        return ToolResult.success("search_opened", engine=engine, query=q, url=search_url,
                                  via="default_browser")

    def browser_search(query: str, engine: str = "google") -> ToolResult:
        """Search using the active browser's omnibox; fall back to default browser search URL."""
        q = str(query).strip()[:500]
        if not q:
            return ToolResult.failure("invalid_args", "empty query")
        if engine not in SEARCH_URLS:
            return ToolResult.failure("invalid_args", "unknown search engine")
        try:
            if is_browser():
                result = browser_address(q, submit=True)
                if result.ok:
                    return ToolResult.success("searched_in_browser", query=q, engine=engine,
                                               via="active_browser")
                return result
        except Exception as exc:
            return ToolResult.failure("tool_error", f"browser search failed: {type(exc).__name__}")
        return search(q, engine)

    def browser_close_window() -> ToolResult:
        """Close only the identified foreground browser and verify it disappeared."""
        if not is_browser():
            return ToolResult.failure("not_found", "Сначала активируй окно браузера")
        manager = window_manager
        if manager is None:
            if not winproc.desktop_allowed("browser_close_window"):
                return ToolResult.failure("denied", "Desktop operations are disabled")
            from jarvisai.winctl.manager import default_window_manager
            manager = default_window_manager()
        result = _window_result(manager.act_current("close", browser_only=True), "browser")
        if not result.ok:
            return result
        return ToolResult.success("browser_window_closed", **dict(result.data),
                                  scope="active_browser_window", closes_all_tabs=True)

    def target(args: Mapping) -> Path | None:
        name = safe_folder_name(str(args.get("name", "")))
        try:
            return directory_for(str(args.get("location", "working"))) / name if name else None
        except (OSError, ValueError):
            return None

    def create_folder(name: str, location: str = "working") -> ToolResult:
        try:
            path = target({"name": name, "location": location})
        except (OSError, ValueError) as exc:
            return ToolResult.failure("not_found", f"working directory unavailable: {type(exc).__name__}")
        if path is None:
            return ToolResult.failure("invalid_args", "bad folder name or unavailable working directory")
        if not policy.classify(path, Operation.CREATE).allowed:
            return ToolResult.failure("denied", "protected location")
        if path.exists():
            return ToolResult.failure("exists", str(path))
        try:
            path.mkdir(parents=False)
        except FileNotFoundError:
            return ToolResult.failure("not_found", str(path.parent))
        except OSError as exc:
            return ToolResult.failure("tool_error", str(exc))
        return ToolResult.success("created", path=str(path))

    _FILE_LOCATIONS = {"working", "work", "рабочая", "рабочая папка", "по умолчанию",
                       "desktop", "documents", "downloads", "pictures", "music", "videos"}
    _MAX_FILE_CONTENT_BYTES = 512 * 1024
    _BINARY_FILE_EXTENSIONS = {
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods", ".odp",
        ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico",
        ".zip", ".7z", ".rar", ".exe", ".dll", ".msi", ".bin",
        ".mp3", ".wav", ".flac", ".ogg", ".mp4", ".mkv", ".mov", ".avi",
        ".sqlite", ".db", ".ttf", ".otf",
    }

    def create_file(name: str, content: str = "", location: str = "working") -> ToolResult:
        """Create one UTF-8 text file without overwriting existing data.

        Files are limited to a single safe filename directly inside a configured/known
        user directory. Creation uses O_EXCL so an existing file or symlink is never
        followed or replaced. Content is data only: this tool never executes it.
        """
        if not isinstance(name, str) or not isinstance(content, str) or not isinstance(location, str):
            return ToolResult.failure("invalid_args", "file name, content and location must be text")
        filename = safe_folder_name(name)
        if not filename:
            return ToolResult.failure("invalid_args", "invalid file name")
        suffix = Path(filename).suffix.casefold()
        if suffix in _BINARY_FILE_EXTENSIONS:
            return ToolResult.failure("not_supported", "this tool creates UTF-8 text files, not binary document/media formats")
        if len(content) > _MAX_FILE_CONTENT_BYTES:
            return ToolResult.failure("invalid_args", "file content exceeds 512 KiB")
        if "\x00" in content:
            return ToolResult.failure("invalid_args", "file content contains a NUL character")
        try:
            payload = content.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            return ToolResult.failure("invalid_args", "content cannot be encoded as UTF-8")
        if len(payload) > _MAX_FILE_CONTENT_BYTES:
            return ToolResult.failure("invalid_args", "file content exceeds 512 KiB when encoded as UTF-8")
        location_key = location.strip().casefold()
        if location_key not in _FILE_LOCATIONS:
            return ToolResult.failure("invalid_args", "unsupported file destination")
        try:
            base = directory_for(location_key).resolve(strict=True)
            if not base.is_dir():
                return ToolResult.failure("not_found", "destination directory is unavailable")
            path = base / filename
            # The filename must remain a direct child; never accept nested paths.
            if path.parent.resolve(strict=True) != base:
                return ToolResult.failure("denied", "file must be created directly in the selected directory")
        except (OSError, RuntimeError, ValueError) as exc:
            return ToolResult.failure("not_found", f"destination directory unavailable: {type(exc).__name__}")

        verdict = policy.classify(path, Operation.CREATE)
        if not verdict.allowed:
            return ToolResult.failure("denied", verdict.reason or "protected location")

        created = False
        try:
            # Exclusive create is race-safe and refuses existing files and symlinks.
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            created = True
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            return ToolResult.failure("exists", str(path))
        except OSError as exc:
            if created:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            return ToolResult.failure("tool_error", f"file creation failed: {type(exc).__name__}: {exc}")
        import hashlib
        return ToolResult.success("file_created", path=str(path), name=filename,
                                  size_bytes=len(payload), encoding="utf-8",
                                  sha256=hashlib.sha256(payload).hexdigest())

    def file_create_risk(args: Mapping) -> Risk:
        filename = safe_folder_name(str(args.get("name", "")))
        location = str(args.get("location", "working")).strip().casefold()
        if not filename or location not in _FILE_LOCATIONS:
            return Risk.SAFE
        try:
            path = directory_for(location) / filename
            return policy.classify(path, Operation.CREATE).risk
        except (OSError, RuntimeError, ValueError):
            return Risk.CONFIRM

    def folder_risk(args: Mapping) -> Risk:
        path = target(args)
        if path is None:
            return Risk.SAFE
        location = str(args.get("location", "working")).strip().casefold()
        if location in {"working", "work", "рабочая", "рабочая папка", "по умолчанию"}:
            try:
                # The user explicitly selected this directory in Settings; creating a
                # direct child there is a normal, low-risk file operation.
                if path.parent.resolve() == current_working_directory():
                    return Risk.SAFE
            except (OSError, ValueError):
                pass
        return policy.classify(path, Operation.CREATE).risk

    def find_files(query: str, limit: int = 20) -> ToolResult:
        q = query.strip()
        if not q:
            return ToolResult.failure("invalid_args", "empty file name")
        found: list[tuple[float, str]] = []
        deadline = time.monotonic() + 8.0
        # По умолчанию ищем во всём профиле пользователя, а не только в трёх папках.
        # В тестах/встроенных сценариях явно переданные search_roots сохраняют приоритет.
        if search_roots is not None:
            roots = [Path(p).expanduser() for p in search_roots]
        else:
            user_home = (home or Path.home()).expanduser()
            roots = []
            try:
                roots.append(current_working_directory())
            except (OSError, ValueError):
                return ToolResult.failure("not_found", "configured working directory does not exist")
            if user_home not in roots:
                roots.append(user_home)
            if os.name == "nt":
                # Кроме профиля пользователя, проверяем корни доступных дисков. Папки Windows,
                # Program Files, Users (уже пройден) и системные каталоги отсеиваются ниже.
                for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                    drive_root = Path(f"{letter}:\\")
                    if drive_root.is_dir() and drive_root not in roots:
                        roots.append(drive_root)
        system_root = Path((home or Path.home()).anchor) if os.name == "nt" else None
        for root in roots:
            root = Path(root).expanduser()
            if not root.is_dir():
                continue
            for cur, dirs, files in os.walk(root, onerror=lambda _exc: None):
                blocked = _SKIP_DIRS | ({"users"} if system_root is not None and root == system_root
                                         and Path(cur) == root else set())
                dirs[:] = [d for d in dirs if not d.startswith(".") and d.casefold() not in blocked]
                for filename in files:
                    if filename.startswith("."):
                        continue
                    score = _file_match_score(q, filename)
                    if score >= 0.68:
                        found.append((score, os.path.join(cur, filename)))
                if time.monotonic() > deadline:
                    break
            if time.monotonic() > deadline:
                break
        if not found:
            return ToolResult.failure("not_found", query)
        found.sort(key=lambda item: (-item[0], item[1].casefold()))
        paths = [path for _, path in found[:limit]]
        return ToolResult.success(f"found {len(paths)}", paths=paths, truncated=len(found) > limit)

    def open_folder(location: str = "", name: str = "") -> ToolResult:
        try:
            if location:
                base = directory_for(location)
                path = base / name if name else base
            else:
                base = current_working_directory()
                path = (base / name).expanduser() if name else base
            if not path.exists() or not path.is_dir():
                return ToolResult.failure("not_found", str(path))
            if sys.platform == "win32":
                if not winproc.desktop_allowed(f"startfile({path})"):
                    return ToolResult.failure("not_supported", "folder open blocked by test guard")
                os.startfile(str(path))  # type: ignore[attr-defined]
                return ToolResult.success("folder_opened", path=str(path))
            return ToolResult.success("folder_opened", path=str(path)) if opener(path.as_uri()) else ToolResult.failure("tool_error", "file manager did not open")
        except (OSError, ValueError, AttributeError) as exc:
            return ToolResult.failure("tool_error", f"folder open failed: {type(exc).__name__}")

    def open_settings(page: str = "home") -> ToolResult:
        pages = {
            "home": "ms-settings:", "sound": "ms-settings:sound", "network": "ms-settings:network",
            "bluetooth": "ms-settings:bluetooth", "display": "ms-settings:display",
            "update": "ms-settings:windowsupdate", "apps": "ms-settings:appsfeatures",
            "power": "ms-settings:powersleep", "printers": "ms-settings:printers",
            "language": "ms-settings:regionlanguage", "personalization": "ms-settings:personalization",
            "privacy": "ms-settings:privacy",
        }
        uri = pages.get(page)
        if not uri:
            return ToolResult.failure("invalid_args", "unknown settings page")
        try:
            return ToolResult.success("settings_opened", page=page) if settings_open(uri) else ToolResult.failure("not_supported", "Windows Settings URI unavailable")
        except Exception as exc:
            return ToolResult.failure("tool_error", f"settings open failed: {type(exc).__name__}")

    def screenshot(region: str = "screen") -> ToolResult:
        if region not in {"screen", "window"}:
            return ToolResult.failure("invalid_args", "unknown screenshot region")
        result = take_screenshot(region)
        if not result.ok:
            return result
        raw_path = result.data.get("path")
        if not raw_path:
            return ToolResult.failure("tool_error", "screenshot handler reported success without a file path")
        try:
            saved = Path(str(raw_path))
            if not saved.is_file() or saved.stat().st_size < 32:
                return ToolResult.failure("tool_error", "screenshot handler reported success but file is missing or empty")
            with saved.open("rb") as stream:
                if stream.read(8) != b"\x89PNG\r\n\x1a\n":
                    return ToolResult.failure("tool_error", "screenshot file is not a valid PNG")
        except OSError as exc:
            return ToolResult.failure("tool_error", f"screenshot verification failed: {type(exc).__name__}")
        return result

    def volume_set(level: int) -> ToolResult:
        if isinstance(level, bool) or not 0 <= int(level) <= 100:
            return ToolResult.failure("invalid_args", "volume must be between 0 and 100")
        return set_volume("set", int(level))

    def volume_change(delta: int) -> ToolResult:
        if isinstance(delta, bool) or not -100 <= int(delta) <= 100:
            return ToolResult.failure("invalid_args", "volume delta must be between -100 and 100")
        return set_volume("change", int(delta))

    def volume_mute(muted: bool) -> ToolResult:
        return set_volume("mute", bool(muted))

    def mouse_action(button: str = "left", double: bool = False) -> ToolResult:
        if sys.platform != "win32":
            return ToolResult.failure("not_supported", "mouse input requires Windows")
        if not winproc.desktop_allowed("mouse_click"):
            return ToolResult.failure("not_supported", "mouse input blocked by test guard")
        try:
            import ctypes
            flags = (0x0002, 0x0004) if button == "left" else (0x0008, 0x0010)
            api = ctypes.windll.user32
            clicks = 2 if double else 1
            for _ in range(clicks):
                api.mouse_event(flags[0], 0, 0, 0, 0)
                api.mouse_event(flags[1], 0, 0, 0, 0)
            return ToolResult.success("clicked", button=button, double=bool(double))
        except Exception as exc:
            return ToolResult.failure("tool_error", f"mouse click failed: {type(exc).__name__}")

    def mouse_scroll(direction: str = "down", amount: int = 3) -> ToolResult:
        if sys.platform != "win32":
            return ToolResult.failure("not_supported", "mouse input requires Windows")
        if not 1 <= int(amount) <= 30:
            return ToolResult.failure("invalid_args", "scroll amount must be 1..30")
        if not winproc.desktop_allowed("mouse_scroll"):
            return ToolResult.failure("not_supported", "mouse input blocked by test guard")
        try:
            import ctypes
            delta = (120 if direction == "up" else -120) * int(amount)
            ctypes.windll.user32.mouse_event(0x0800, 0, 0, delta, 0)
            return ToolResult.success("scrolled", direction=direction, amount=int(amount))
        except Exception as exc:
            return ToolResult.failure("tool_error", f"mouse scroll failed: {type(exc).__name__}")

    # UI Automation использует семантические имена контролов, а не координаты мыши.
    native_ui = ui_automation is None
    if native_ui:
        try:
            from jarvisai.ui_automation import WindowsUIAutomation
            ui_automation = WindowsUIAutomation(window_manager=window_manager)
        except Exception:
            ui_automation = None

    def ui_backend_call(method: str, **kwargs) -> ToolResult:
        if ui_automation is None:
            return ToolResult.failure("not_supported", "Windows UI Automation недоступен")
        callback = getattr(ui_automation, method, None)
        if not callable(callback):
            return ToolResult.failure("not_supported", f"UI Automation method unavailable: {method}")
        try:
            result = callback(**kwargs)
            return result if isinstance(result, ToolResult) else ToolResult.failure(
                "tool_error", "UI Automation returned an invalid result")
        except Exception as exc:
            return ToolResult.failure("ui_automation_error", f"{type(exc).__name__}: {exc}")

    def integration_windows():
        if window_manager is not None:
            return window_manager
        from jarvisai.winctl.manager import default_window_manager
        return default_window_manager()

    def integration_unavailable(action: str) -> bool:
        return native_ui and (sys.platform != "win32" or not winproc.desktop_allowed(action))

    def happ_connect(profile: str) -> ToolResult:
        profile = profile.strip()
        if not profile or len(profile) > 200:
            return ToolResult.failure("invalid_args", "Happ server name must contain 1..200 characters")
        if integration_unavailable("happ_connect"):
            return ToolResult.failure("integration_windows_required", "Happ control requires Windows")
        manager = integration_windows()

        def windows():
            return [win for win in manager.list_windows("happ") if win.process.casefold() == "happ.exe"]

        matches = windows()
        if not matches:
            launched = open_app("happ")
            if not launched.ok:
                return launched
            deadline = time.monotonic() + 6
            while not matches and time.monotonic() < deadline:
                time.sleep(0.2)
                matches = windows()
        if len(matches) > 1:
            return ToolResult.failure("happ_window_ambiguous", "More than one Happ window")
        if not matches:
            return ToolResult.failure("happ_window_unavailable", "Happ window not found")
        win = matches[0]
        if win.minimized:
            manager.act("focus", "happ")
        return ui_backend_call("connect_happ", hwnd=win.hwnd, pid=win.pid, profile=profile)

    def play_media(query: str, *, episode=None) -> ToolResult:
        query = query.strip()
        if not query or len(query) > 300:
            return ToolResult.failure("invalid_args", "Media query must contain 1..300 characters")
        if integration_unavailable("play_media"):
            return ToolResult.failure("integration_windows_required", "Browser control requires Windows")
        opened = open_url("https://www.youtube.com/results?search_query=" + quote_plus(query))
        if not opened.ok:
            return opened
        manager = integration_windows()
        from jarvisai.apps.known import BROWSER_IDS, PROCESS_HINTS
        browsers = {proc for name in BROWSER_IDS for proc in PROCESS_HINTS[name]}
        browsers.update({"chromium.exe", "opera_gx.exe", "yandex.exe"})

        def foreground():
            for win in manager.list_windows():
                if win.foreground and win.process.casefold() in browsers:
                    return win.hwnd, win.pid
            return None

        extra = {"episode": episode} if episode is not None else {}
        return ui_backend_call("play_youtube", query=query, foreground=foreground, open_watch=open_url, **extra)

    def play_episode(title: str, number: int, season: int = 0) -> ToolResult:
        from jarvisai.agent.task_phrases import Episode, title_reference
        if title_reference(title) or not 1 <= number <= 999 or not 0 <= season <= 999:
            return ToolResult.failure("invalid_args")
        if re.search(r"[а-яё]", title, re.I):
            suffix = f"{number} серия" + (f" {season} сезон" if season else "")
        else:
            suffix = f"episode {number}" + (f" season {season}" if season else "")
        return play_media(f"{title} {suffix}", episode=Episode(title, number, season))

    def site_task(site: str, query: str, engine: str, browser: str = "",
                  play: bool = True, position: int = 0, direct: bool = False, search_only: bool = False) -> ToolResult:
        from jarvisai.agent.nlu.interaction import BROWSERS
        from jarvisai.licensing.tiers import Tier

        site, query = site.strip(), query.strip()
        if (not 0 < len(site) <= 160 or not 0 < len(query) <= 300 or engine not in SEARCH_URLS
                or not 0 <= position <= 999 or (browser and browser not in BROWSERS)):
            return ToolResult.failure("invalid_args")
        if not pro_browser_access():
            return ToolResult.failure("plan_required", required_plan=Tier.PRO.value)
        if integration_unavailable("browser.site_task"):
            return ToolResult.failure("integration_windows_required", "Browser control requires Windows")
        if ui_automation is None or not callable(getattr(ui_automation, "run_site_task", None)):
            return ToolResult.failure("not_supported", "Browser accessibility control is unavailable")

        from jarvisai.agent.nlu.slots import site_url
        from jarvisai.tools.web_results import public_destination

        direct_url = public_destination(site_url(site) or "") if direct and not position else ""
        search_url = SEARCH_URLS[engine] + quote_plus(site)
        start_url = direct_url or search_url
        opened = open_in_browser(start_url, browser) if browser else open_url(start_url)
        if not opened.ok:
            return opened
        foreground = observe_browser(integration_windows(), browser)

        def navigate(url, tab):
            if not public_destination(url):
                return ToolResult.failure("invalid_args")
            return browser_address(url, submit=True, still_target=lambda: tab() is not None)

        result = ui_backend_call("run_site_task", search_url=search_url, site=site, query=query, play=play,
                                 position=position, direct_url=direct_url, foreground=foreground,
                                 navigate=navigate, send_keys=key_sender, send_text=char_sender, search_only=search_only)
        if browser_task_cancelled and browser_task_cancelled():
            return ToolResult.failure("cancelled")
        return result

    def play_first_result(query: str, browser: str = "yandex_browser") -> ToolResult:
        """Play the first verified YouTube result in the *selected* browser.

        We never redirect an unknown browser to Yandex/default or silently skip
        UI Automation verification of the search query and playback state.
        """
        from jarvisai.agent.nlu.interaction import BROWSERS
        from jarvisai.tools.desktop_media import _BROWSER_EXE
        if not isinstance(query, str) or not 0 < len(query.strip()) <= 300:
            return ToolResult.failure("invalid_args", "Укажи поисковый запрос YouTube.")
        if browser not in BROWSERS:
            return ToolResult.failure("invalid_args", "Неизвестный браузер.")
        if integration_unavailable("play_first_result"):
            return ToolResult.failure("integration_windows_required", "Browser UI control requires Windows")
        manager = integration_windows()
        processes = {p.casefold() for p in _BROWSER_EXE[browser]}
        if browser == "yandex_browser":
            processes.add("yandex.exe")

        def foreground():
            return browser_foreground(manager, processes, browser)

        window = foreground()
        if window is None:
            focus_action = getattr(manager, "act", None)
            if not callable(focus_action):
                return ToolResult.failure("not_found", "Активное окно выбранного браузера не найдено.")
            focus = _window_result(focus_action("focus", browser), browser)
            if not focus.ok:
                return focus
            window = foreground()
        if window is None:
            return ToolResult.failure("focus_denied", "Не удалось подтвердить окно выбранного браузера.")

        def open_in_target(url: str) -> ToolResult:
            return navigate_in_browser(url, browser, expected_window=window)

        result = ui_backend_call("play_youtube", query=query.strip(), foreground=foreground, open_watch=open_in_target)
        queue = result.data.get("queue_urls", ())
        if isinstance(queue, (list, tuple)) and result.data.get("video_id") and queue:
            from jarvisai.ui_automation.integrations import _video_id
            if all(isinstance(url, str) and _video_id(url) for url in queue):
                youtube_results.clear()
                youtube_results.update(browser=browser, urls=tuple(queue),
                                       window=result.data.get("window"), query=query.strip())
        else:
            youtube_results.clear()
        return result

    def ui_click(element: str, window: str = "", control_type: str = "") -> ToolResult:
        if not isinstance(element, str) or not element.strip():
            return ToolResult.failure("invalid_args", "element name is empty")
        result = ui_backend_call("invoke", element=element.strip(), window=window, control_type=control_type)
        if (not result.ok and result.error_code == "not_found" and control_type in ("", "button")
                and result.data.get("tree_complete", True)):
            # Graphic button without an accessible name: use a user-approved visual binding.
            # A missing binding keeps the original (more informative) not-found error.
            bound = ui_backend_call("click_bound", element=element.strip(), window=window)
            if bound.ok or bound.error_code not in {"binding_missing", "not_supported"}:
                return bound
        return result

    def ui_bind_button(label: str, window: str = "", expect_text: str = "", delay: float = 5.0) -> ToolResult:
        if not isinstance(label, str) or not label.strip() or len(label) > 80:
            return ToolResult.failure("invalid_args", "Укажи название действия кнопки (до 80 символов).")
        if integration_unavailable("ui.bind_button"):
            return ToolResult.failure("integration_windows_required", "Привязка кнопки требует Windows")
        return ui_backend_call("bind_button", label=label.strip(), window=window,
                               expect_text=expect_text, delay=float(delay))

    def ui_set_value(element: str, text: str, window: str = "") -> ToolResult:
        if not isinstance(element, str) or not element.strip() or not isinstance(text, str):
            return ToolResult.failure("invalid_args", "element or text is invalid")
        return ui_backend_call("set_value", element=element.strip(), text=text, window=window)

    def ui_select(element: str, value: str, window: str = "") -> ToolResult:
        if not element.strip() or not value.strip():
            return ToolResult.failure("invalid_args", "element or selection is empty")
        return ui_backend_call("select", element=element.strip(), value=value.strip(), window=window)

    def ui_toggle(element: str, state: str = "toggle", window: str = "") -> ToolResult:
        if not isinstance(element, str) or not element.strip() or state not in {"toggle", "on", "off"}:
            return ToolResult.failure("invalid_args", "element or toggle state is invalid")
        return ui_backend_call("toggle", element=element.strip(), state=state, window=window)

    def ui_expand(element: str, expanded: bool = True, window: str = "") -> ToolResult:
        if not isinstance(element, str) or not element.strip() or not isinstance(expanded, bool):
            return ToolResult.failure("invalid_args", "element or expansion state is invalid")
        return ui_backend_call("expand", element=element.strip(), expanded=expanded, window=window)

    def jarvis_ui_call(action: str, target: str = "") -> ToolResult:
        if jarvis_ui is None:
            return ToolResult.failure("not_supported", "JarvisAI internal UI API is unavailable")
        try:
            result = jarvis_ui(action, target)
            return result if isinstance(result, ToolResult) else ToolResult.failure(
                "tool_error", "JarvisAI UI API returned an invalid result")
        except Exception as exc:
            return ToolResult.failure("ui_bridge_error", type(exc).__name__)

    def ui_invoke_risk(args: Mapping[str, object]) -> Risk:
        label = str(args.get("element", "")).casefold()
        dangerous = ("delete", "remove", "удал", "отправ", "send", "publish", "опубликов",
                     "куп", "buy", "purchase", "pay", "оплат", "submit", "подтверд",
                     "uninstall", "деинстал", "format", "форматир")
        return Risk.CONFIRM if any(word in label for word in dangerous) else Risk.SAFE

    def sysinfo(what: str = "all", drive: str = "") -> ToolResult:
        try:
            import psutil
        except ImportError:
            return ToolResult.failure("tool_error", "psutil missing")
        if what == "battery":
            try:
                battery = psutil.sensors_battery()
            except (AttributeError, OSError, NotImplementedError):
                battery = None
            if battery is None or battery.percent is None or not 0 <= battery.percent <= 100:
                return ToolResult.failure("battery_unavailable")
            return ToolResult.success("info", battery_percent=round(float(battery.percent)),
                                      power_plugged=battery.power_plugged)
        if what not in {"all", "cpu", "ram", "gpu", "disk", "os"}:
            return ToolResult.failure("invalid_args", "unknown system information category")
        if drive:
            if what != "disk" or not re.fullmatch(r"[A-Za-z]:?", drive):
                return ToolResult.failure("invalid_args", "invalid drive letter")
            drive = drive[0].upper() + ":"
            if sys.platform != "win32":
                return ToolResult.failure("drive_unavailable", drive=drive)
        data: dict[str, object] = {}
        if what in ("cpu", "all"):
            data["cpu_percent"] = round(float(psutil.cpu_percent(interval=0.2)), 1)
            model = _cpu_model()
            if model:
                data["cpu_model"] = model
            physical = psutil.cpu_count(logical=False)
            logical = psutil.cpu_count(logical=True)
            if physical is not None:
                data["cpu_physical_cores"] = int(physical)
            if logical is not None:
                data["cpu_logical_cores"] = int(logical)
            try:
                freq = psutil.cpu_freq()
                if freq and freq.max:
                    data["cpu_max_mhz"] = round(float(freq.max))
            except Exception:
                pass
        if what in ("ram", "all"):
            vm = psutil.virtual_memory()
            data.update(ram_used_gb=round(vm.used / 2**30, 1), ram_total_gb=round(vm.total / 2**30, 1),
                        ram_percent=round(float(vm.percent), 1))
        if what in ("disk", "all"):
            system_drive = os.environ.get("SystemDrive", "") if sys.platform == "win32" else ""
            volume = drive or (system_drive if re.fullmatch(r"[A-Za-z]:", system_drive) else "")
            root = volume + "\\" if volume else os.path.abspath(os.sep)
            try:
                d = psutil.disk_usage(root)
                data.update(disk_free_gb=round(d.free / 2**30, 1), disk_total_gb=round(d.total / 2**30, 1),
                            disk_used_percent=round(float(d.percent), 1))
                if drive:
                    data["drive"] = drive
            except OSError:
                if what == "disk":
                    return ToolResult.failure("drive_unavailable", drive=drive)
        if what in ("gpu", "all"):
            gpu = (gpu_probe or _gpu_specs)()
            data.update(gpu)
            if what == "gpu" and not gpu:
                return ToolResult.failure("not_supported", "GPU details are unavailable on this system")
        if what in ("os", "all"):
            data["os_name"] = platform.system()
            data["os_version"] = platform.release()
            data["architecture"] = platform.machine()
        return ToolResult.success("info", **data)

    def current_local_time() -> ToolResult:
        from jarvisai.system.clock import local_clock_data
        return ToolResult.success("local_time", **local_clock_data())

    weather_provider_holder = [weather_provider]

    def current_weather(location: str = "") -> ToolResult:
        requested = str(location or "").strip()
        if not requested:
            try:
                requested = (weather_default_location() if callable(weather_default_location)
                             else weather_default_location) or ""
                requested = str(requested).strip()
            except Exception as exc:
                return ToolResult.failure("tool_error", f"weather location setting unavailable: {type(exc).__name__}")
        if not requested:
            return ToolResult.failure("location_required", "Укажи город или задай город по умолчанию в настройках")
        try:
            if weather_provider_holder[0] is None:
                from jarvisai.system.weather import OpenMeteoProvider
                weather_provider_holder[0] = OpenMeteoProvider()
            provider = weather_provider_holder[0]
            getter = getattr(provider, "current", None)
            if not callable(getter):
                return ToolResult.failure("not_supported", "weather provider has no current() method")
            data = getter(requested)
            if not isinstance(data, Mapping) or data.get("temperature_c") is None:
                return ToolResult.failure("tool_error", "weather provider returned incomplete data")
            return ToolResult.success("weather_current", **dict(data))
        except Exception as exc:
            from jarvisai.system.weather import WeatherLocationNotFound, WeatherNetworkError
            if isinstance(exc, WeatherLocationNotFound):
                return ToolResult.failure("location_not_found", str(exc))
            if isinstance(exc, WeatherNetworkError):
                return ToolResult.failure("network_unavailable", str(exc))
            return ToolResult.failure("tool_error", f"weather lookup failed: {type(exc).__name__}")

    reg.register(ToolSpec("power.action", "Выключить, перезагрузить, усыпить или заблокировать компьютер",
                          (Param("action", str, True, None, ("shutdown", "restart", "sleep", "lock")),),
                          Risk.STRICT, power_scheduler or _default_power_scheduler))
    reg.register(ToolSpec("app.open", "Открыть приложение Windows; elevation вызывает стандартный UAC",
                          (Param("name", str), Param("elevated", bool, False, False)), Risk.SAFE, open_app))
    reg.register(ToolSpec("app.close", "Штатно закрыть названное приложение или активное окно",
                          (Param("name", (str, type(None)), False, None),), Risk.SAFE, close_app))
    reg.register(ToolSpec("app.happ_connect", "Подключиться к сохранённому серверу Happ по имени",
                          (Param("profile", str),), Risk.SAFE, happ_connect))
    reg.register(ToolSpec("web.play_media", "Найти и воспроизвести песню или видео на YouTube",
                          (Param("query", str),), Risk.SAFE, play_media))
    reg.register(ToolSpec("media.episode", "Найти и открыть указанный эпизод",
                          (Param("title", str), Param("number", int), Param("season", int, False, 0)),
                          Risk.SAFE, play_episode))
    reg.register(ToolSpec("workflow.play_first_result", "Воспроизвести первый проверенный результат YouTube в выбранном браузере",
                          (Param("query", str), Param("browser", str, False, "yandex_browser")),
                          Risk.SAFE, play_first_result))
    reg.register(ToolSpec("web.open_url", "Открыть http(s)-ссылку в браузере", (Param("url", str),),
                          Risk.SAFE, open_requested_website))
    reg.register(ToolSpec("web.search", "Поиск в интернете",
                          (Param("query", str), Param("engine", str, False, "google", tuple(SEARCH_URLS))),
                          Risk.SAFE, search))
    reg.register(ToolSpec("web.search_results", "Прочитать результаты поиска", (Param("query", str),),
                          Risk.SAFE, web_search_results))
    reg.register(ToolSpec("web.lookup_site", "Открыть сайт по названию", (Param("name", str), Param("browser", str, False, "")),
                          Risk.SAFE, lookup_site))
    reg.register(ToolSpec("web.follow_result", "Открыть найденный адрес",
                          (Param("url", str), Param("title", str, False, ""), Param("browser", str, False, "")),
                          Risk.SAFE, follow_result))
    reg.register(ToolSpec("web.active_results", "Прочитать результаты в активном браузере", (),
                          Risk.SAFE, lambda: ui_backend_call("browser_search_results")))
    reg.register(ToolSpec("browser.open_url", "Открыть URL в выбранном браузере без смены на браузер по умолчанию",
                          (Param("url", str), Param("browser", str)), Risk.SAFE, open_requested_website))
    reg.register(ToolSpec("browser.navigate_url", "Перейти по URL в текущей вкладке указанного браузера",
                          (Param("url", str), Param("browser", str)), Risk.SAFE, navigate_in_browser))
    reg.register(ToolSpec("media.control", "Управлять музыкой через системные мультимедийные клавиши Windows",
                          (Param("action", str, True, None,
                                 ("play", "pause", "toggle", "stop", "next", "previous")),), Risk.SAFE, media_control))
    reg.register(ToolSpec("browser.video_control", "Управлять аудио- или видеоплеером активной вкладки",
                          (Param("action", str, True, None,
                                 ("play", "pause", "stop", "next", "previous", "mute", "unmute", "fullscreen",
                                  "exit_fullscreen", "scroll_down", "scroll_up")),
                           Param("browser", str, False, ""), Param("site", str, False, "")),
                          Risk.SAFE, browser_video_control))
    reg.register(ToolSpec("browser.page_search", "Ввести текст в поле поиска сайта",
                          (Param("query", str), Param("submit", bool, False, True), Param("site", str, False, "")),
                          Risk.SAFE, browser_page_search))
    reg.register(ToolSpec("browser.address", "Ввести текст в адресную строку активного браузера",
                          (Param("text", str), Param("submit", bool, False, False)), Risk.SAFE, browser_address))
    reg.register(ToolSpec("browser.site_task", "Найти сайт и результат во встроенном поиске",
                          (Param("site", str), Param("query", str), Param("engine", str, True, None, tuple(SEARCH_URLS)),
                           Param("browser", str, False, ""), Param("play", bool, False, True),
                           Param("position", int, False, 0), Param("direct", bool, False, False),
                           Param("search_only", bool, False, False)),
                          Risk.SAFE, site_task))
    reg.register(ToolSpec("browser.search", "Выполнить поиск в активном браузере",
                          (Param("query", str), Param("engine", str, False, "google", tuple(SEARCH_URLS))),
                          Risk.SAFE, browser_search))
    reg.register(ToolSpec("browser.close_window", "Закрыть активное окно браузера вместе со всеми вкладками",
                          (), Risk.SAFE, browser_close_window))
    reg.register(ToolSpec("keyboard.type", "Напечатать текст в активном поле",
                          (Param("text", str),), Risk.SAFE, type_text))
    reg.register(ToolSpec("keyboard.press", "Нажать разрешённую клавишу или сочетание",
                          (Param("keys", list), Param("target", str, False, "", ("", "browser"))), Risk.SAFE, press_keys))
    _TEXT_STEM_EXTS = (".txt", ".md", ".py", ".js", ".json", ".csv", ".log", ".html", ".css", ".xml", ".yaml")

    def open_file_with(name: str, app: str, location: str = "working", stem_search: bool = False) -> ToolResult:
        """Открыть СУЩЕСТВУЮЩИЙ файл в текстовом редакторе. Ничего не создаёт и не меняет."""
        if not all(isinstance(v, str) for v in (name, app, location)) or not isinstance(stem_search, bool):
            return ToolResult.failure("invalid_args", "name, app and location must be text")
        filename = safe_folder_name(name)
        if not filename or not app.strip():
            return ToolResult.failure("invalid_args", "invalid file name or editor")
        roots: list[Path] = []
        try:
            keys = [location.strip().casefold()] if location.strip().casefold() not in {"", "working"} else ["working"]
            keys += [k for k in ("working", "desktop", "documents", "downloads") if k not in keys]
            for key in keys:
                try:
                    base = directory_for(key).resolve(strict=True)
                except (OSError, RuntimeError, ValueError):
                    continue
                if base.is_dir() and base not in roots:
                    roots.append(base)
        except (OSError, ValueError):
            roots = []
        found: list[Path] = []
        for base in roots:
            try:
                entries = {p.name.casefold(): p for p in base.iterdir() if p.is_file() and not p.is_symlink()}
            except OSError:
                continue
            hit = entries.get(filename.casefold())
            if hit is None and stem_search:
                stem = Path(filename).stem.casefold()
                hits = [p for n, p in entries.items() if Path(n).stem == stem and Path(n).suffix in _TEXT_STEM_EXTS]
                hit = hits[0] if len(hits) == 1 else None
                if len(hits) > 1:
                    return ToolResult.failure("ambiguous", "several files match", candidates=sorted(p.name for p in hits)[:5],
                                              slot="file_name")
            if hit is not None:
                found.append(hit)
                break                              # первая подходящая папка по приоритету: рабочая → стол → документы
        if not found:
            return ToolResult.failure("not_found", filename, action="file")
        path = found[0]
        if not policy.classify(path, Operation.READ).allowed:
            return ToolResult.failure("denied", "protected location")
        try:
            outcome = (file_opener or _default_file_opener)(app.strip().casefold(), path)
        except Exception as exc:                   # noqa: BLE001
            return ToolResult.failure("launch_failed", f"{type(exc).__name__}: {exc}")
        if outcome == "ok":
            return ToolResult.success("opened_with", path=str(path), app=app)
        if outcome == "not_found":
            return ToolResult.failure("not_found", app, action="app")
        return ToolResult.failure("not_supported", "this editor cannot be launched with a file argument")

    def _path_risk(args: Mapping[str, object]) -> Risk:
        path = str(args.get("path", ""))
        mode = args.get("mode", "open")
        if mode == "run" or Path(path).suffix.casefold() in {".exe", ".com", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".lnk"}:
            return Risk.STRICT if mode == "run" else Risk.SAFE
        return Risk.SAFE

    def open_file_path(path: str, mode: str = "open") -> ToolResult:
        """Open a real file by absolute path; explicitly running code needs UI confirmation.

        Never pass user text to a shell. Windows ShellExecute opens ordinary documents,
        while batch/executable files can only be launched through the separate `run` mode.
        """
        from jarvisai.understanding.pathcmd import absolute_windows_path
        if not isinstance(path, str) or mode not in ("open", "run") or not absolute_windows_path(path):
            return ToolResult.failure("invalid_args", "Укажи полный путь к файлу Windows.")
        if sys.platform != "win32":
            return ToolResult.failure("not_supported", "Открытие файла по пути доступно только на Windows.")
        if not winproc.desktop_allowed("files.open_path"):
            return ToolResult.failure("not_supported", "Desktop actions are blocked by test guard.")
        try:
            target = Path(os.path.expandvars(path)).expanduser().resolve(strict=True)
        except (OSError, RuntimeError, ValueError) as exc:
            return ToolResult.failure("not_found", "Файл по указанному пути не найден.", path=path)
        if not target.is_file():
            return ToolResult.failure("not_found", "По указанному пути нет файла.", path=path)
        if not policy.classify(target, Operation.READ).allowed:
            return ToolResult.failure("denied", "Доступ к этому файлу запрещён.")
        extension = target.suffix.casefold()
        executable = extension in {".exe", ".com", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".msi", ".lnk"}
        if mode == "run" and extension not in {".exe", ".com", ".bat", ".cmd"}:
            return ToolResult.failure("not_supported", "Запуск этого типа файла не поддерживается. Используй «открой файл» для просмотра.")
        if mode == "run" and path.startswith("\\\\"):
            return ToolResult.failure("denied", "Запуск скриптов с сетевых путей запрещён.")
        try:
            if mode == "open" and executable:
                # For scripts open as TEXT rather than accidentally executing code.
                if extension == ".exe":
                    return ToolResult.failure("not_supported", "Для EXE используй явную команду «запусти файл».")
                winproc.default_popen()(["notepad.exe", str(target)], close_fds=True)
            else:
                # ShellExecute's file association; no shell command or string concatenation.
                os.startfile(str(target))
        except OSError as exc:
            return ToolResult.failure("launch_failed", f"Не удалось открыть файл: {type(exc).__name__}.")
        return ToolResult.success("Запуск запрошен." if mode == "run" else "Открытие запрошено.",
                                  path=str(target), mode=mode, requested=True)

    reg.register(ToolSpec("files.open_path", "Открыть файл по абсолютному пути Windows",
                          (Param("path", str), Param("mode", str, False, "open", ("open", "run"))),
                          Risk.SAFE, open_file_path, _path_risk))
    reg.register(ToolSpec("files.open_with", "Открыть существующий файл в текстовом редакторе",
                          (Param("name", str), Param("app", str), Param("location", str, False, "working"),
                           Param("stem_search", bool, False, False)),
                          Risk.SAFE, open_file_with))
    reg.register(ToolSpec("files.create_folder", "Создать папку",
                          (Param("name", str), Param("location", str, False, "working")),
                          Risk.SAFE, create_folder, folder_risk))
    reg.register(ToolSpec("files.create_file", "Создать текстовый файл без перезаписи",
                          (Param("name", str), Param("content", str, False, ""),
                           Param("location", str, False, "working",
                                 ("working", "desktop", "documents", "downloads", "pictures", "music", "videos"))),
                          Risk.SAFE, create_file, file_create_risk))
    reg.register(ToolSpec("files.find", "Найти файл по имени", (Param("query", str),), Risk.SAFE, find_files))
    reg.register(ToolSpec("files.open_folder", "Открыть папку пользователя",
                          (Param("location", str, False, ""), Param("name", str, False, "")), Risk.SAFE, open_folder))
    reg.register(ToolSpec("system.open_settings", "Открыть настройки Windows",
                          (Param("page", str, False, "home", tuple(("home", "sound", "network", "bluetooth", "display", "update", "apps", "power", "printers", "language", "personalization", "privacy"))),),
                          Risk.SAFE, open_settings))
    reg.register(ToolSpec("system.screenshot", "Сделать скриншот экрана или активного окна",
                          (Param("region", str, False, "screen", ("screen", "window")),), Risk.SAFE, screenshot))
    # Эти простые действия уже доступны в Core; регистрируем их сразу, а не оставляем
    # только как будущий контракт Windows Control Engine.
    window_tools = {
        "window.minimize_all": "minimize_all", "window.minimize": "minimize",
        "window.maximize": "maximize", "window.restore": "restore",
        "window.close": "close", "window.switch": "switch",
    }
    def _targeted_window(action: str, name: str | None):
        if name is not None and not isinstance(name, str):
            return ToolResult.failure("invalid_args", "window name must be text")
        if not name or not name.strip():
            return _window_action(action, window_api)          # прежнее поведение: активное окно
        manager = window_manager
        if manager is None:
            from jarvisai.winctl.manager import default_window_manager
            manager = default_window_manager()
        return _window_result(manager.act(action, name.strip()), name.strip())

    def _window_list(name: str | None = None) -> ToolResult:
        manager = window_manager
        if manager is None:
            from jarvisai.winctl.manager import default_window_manager
            manager = default_window_manager()
        try:
            wins = manager.list_windows((name or "").strip() or None)
        except Exception as exc:
            return ToolResult.failure("tool_error", f"window list failed: {type(exc).__name__}")
        rows = [{"title": w.title, "process": w.process, "pid": w.pid, "minimized": w.minimized,
                 "maximized": w.maximized, "foreground": w.foreground} for w in wins]
        return ToolResult.success(f"windows: {len(rows)}", windows=rows, count=len(rows))

    for tool_name, action in window_tools.items():
        if tool_name == "window.minimize_all":
            reg.register(ToolSpec(tool_name, "Свернуть все окна", (), Risk.SAFE,
                                  lambda _action=action: _window_action(_action, window_api)))
            continue
        reg.register(ToolSpec(tool_name, f"Управление окном: {action}",
                              (Param("name", (str, type(None)), False, None),), Risk.SAFE,
                              lambda name=None, _action=action: _targeted_window(
                                  "focus" if _action == "switch" else _action, name)
                              if (name or "").strip() else _window_action(_action, window_api)))
    for action in ("tile_left", "tile_right"):
        reg.register(ToolSpec(f"window.{action}", "Разместить окно на половине экрана",
                              (Param("name", str),), Risk.SAFE,
                              lambda name, action=action: _targeted_window(action, name)
                              if name.strip() else ToolResult.failure("invalid_args", "window name required")))
    def active_window_info() -> ToolResult:
        result = _window_list()
        if not result.ok:
            return result
        active = next((row for row in result.data.get("windows", ()) if row.get("foreground")), None)
        if not active or not active.get("title"):
            return ToolResult.failure("active_window_unknown")
        return ToolResult.success("active_window", title=active["title"], process=active.get("process", ""))

    reg.register(ToolSpec("window.foreground_title", "Прочитать название активного окна",
                          (), Risk.SAFE, active_window_info))
    reg.register(ToolSpec("window.list", "Список открытых окон",
                          (Param("name", (str, type(None)), False, None),), Risk.SAFE, _window_list))
    reg.register(ToolSpec("system.info", "Характеристики процессора, памяти, видеокарты, диска, ОС и батареи",
                          (Param("what", str, False, "all", ("all", "cpu", "ram", "gpu", "disk", "os", "battery")),
                           Param("drive", str, False, "")), Risk.SAFE, sysinfo))
    reg.register(ToolSpec("system.time", "Текущее локальное время, дата и часовой пояс компьютера",
                          (), Risk.SAFE, current_local_time))
    reg.register(ToolSpec("web.weather", "Текущая погода в указанном городе",
                          (Param("location", str, False, ""),), Risk.SAFE, current_weather))
    reg.register(ToolSpec("system.performance", "Открыть диспетчер задач для просмотра производительности",
                          (), Risk.SAFE, performance_opener or _open_performance_manager))
    reg.register(ToolSpec("agent.run", "Составить, согласовать и выполнить план",
                          (Param("goal", str),), Risk.SAFE, advanced_task or
                          (lambda goal: ToolResult.failure("not_supported", "MAX planner unavailable"))))
    reg.register(ToolSpec("ui.element_state", "Проверить наличие видимого элемента окна для условий сценария",
                          (Param("element", str), Param("window", str, False, ""),
                           Param("control_type", str, False, "")), Risk.SAFE,
                          lambda **args: ui_backend_call("element_state", **args)))
    reg.register(ToolSpec("ui.find", "Проверить элемент окна",
                          (Param("element", str), Param("window", str, False, ""),
                           Param("present", bool, False, True)), Risk.SAFE,
                          lambda **args: ui_backend_call("find", **args)))
    reg.register(ToolSpec("ui.focus", "Перевести фокус на доступный элемент",
                          (Param("element", str), Param("window", str, False, "")), Risk.SAFE,
                          lambda **args: ui_backend_call("focus", **args)))
    reg.register(ToolSpec("ui.scroll", "Прокрутить доступный элемент",
                          (Param("element", str), Param("direction", str, True, None,
                           ("up", "down", "left", "right")), Param("window", str, False, "")), Risk.SAFE,
                          lambda **args: ui_backend_call("scroll", **args)))
    reg.register(ToolSpec("ui.inspect", "Осмотреть активное окно",
                          (Param("window", str, False, ""),), Risk.SAFE,
                          lambda window="": ui_backend_call("inspect", window=window)))
    reg.register(ToolSpec("ui.read_region", "Прочитать видимый угол окна",
                          (Param("region", str, True, None, ("top_left", "top_right", "bottom_left", "bottom_right")),
                           Param("numbers", bool, False, False), Param("window", str, False, "")),
                          Risk.SAFE, lambda **args: ui_backend_call("read_region", **args)))
    ordinal_params = (Param("index", int), Param("control_type", str, False, ""), Param("window", str, False, ""))
    reg.register(ToolSpec("ui.ordinal_item", "Найти видимый элемент по порядку", ordinal_params,
                          Risk.SAFE, lambda **args: ui_backend_call("ordinal_item", **args)))
    reg.register(ToolSpec("ui.ordinal_invoke", "Активировать проверенный элемент",
                          (*ordinal_params, Param("identity", str), Param("name", str), Param("handle", str)),
                          Risk.STRICT, lambda **args: ui_backend_call("ordinal_invoke", **args)))
    # Обёртки с фиксированным методом: реестр проверяет параметры до обращения к UIA.
    reg.register(ToolSpec("ui.click", "Нажать элемент по имени",
                          (Param("element", str), Param("window", str, False, ""),
                           Param("control_type", str, False, "")), Risk.SAFE, ui_click, ui_invoke_risk))
    reg.register(ToolSpec("ui.bind_button", "Запомнить графическую кнопку под курсором",
                          (Param("label", str), Param("window", str, False, ""),
                           Param("expect_text", str, False, ""), Param("delay", (int, float), False, 5.0)),
                          Risk.CONFIRM, ui_bind_button))
    reg.register(ToolSpec("ui.set_value", "Заполнить UI-поле",
                          (Param("element", str), Param("text", str), Param("window", str, False, "")),
                          Risk.SAFE, ui_set_value))
    reg.register(ToolSpec("ui.select", "Выбрать вариант UI",
                          (Param("element", str), Param("value", str), Param("window", str, False, "")),
                          Risk.SAFE, ui_select))
    reg.register(ToolSpec("ui.toggle", "Переключить UI-флаг",
                          (Param("element", str), Param("state", str, False, "toggle", ("toggle", "on", "off")),
                           Param("window", str, False, "")), Risk.SAFE, ui_toggle))
    reg.register(ToolSpec("ui.expand", "Раскрыть или свернуть элемент интерфейса",
                          (Param("element", str), Param("expanded", bool, False, True),
                           Param("window", str, False, "")), Risk.SAFE, ui_expand))
    reg.register(ToolSpec("jarvis.ui.navigate", "Перейти в раздел Jarvis",
                          (Param("page", str, True, None, ("home", "jarvis", "chat", "settings")),),
                          Risk.SAFE, lambda page: jarvis_ui_call("navigate", page)))
    reg.register(ToolSpec("jarvis.ui.window", "Управлять окном Jarvis",
                          (Param("action", str, True, None, ("show", "minimize", "maximize", "restore")),),
                          Risk.SAFE, lambda action: jarvis_ui_call("window", action)))
    reg.register(ToolSpec("jarvis.ui.voice", "Включить или отключить голосовое управление Jarvis",
                          (Param("enabled", bool),), Risk.SAFE,
                          lambda enabled: jarvis_ui_call("voice", "on" if enabled else "off")))
    reg.register(ToolSpec("volume.change", "Изменить системную громкость",
                          (Param("delta", int),), Risk.SAFE, volume_change))
    reg.register(ToolSpec("volume.set", "Установить системную громкость",
                          (Param("level", int),), Risk.SAFE, volume_set))
    reg.register(ToolSpec("volume.mute", "Включить или отключить звук",
                          (Param("muted", bool),), Risk.SAFE, volume_mute))
    reg.register(ToolSpec("mouse.click", "Щёлкнуть мышью",
                          (Param("button", str, False, "left", ("left", "right")), Param("double", bool, False, False)),
                          Risk.SAFE, mouse_action))
    reg.register(ToolSpec("mouse.scroll", "Прокрутить колесо мыши",
                          (Param("direction", str, False, "down", ("up", "down")), Param("amount", int, False, 3)),
                          Risk.SAFE, mouse_scroll))

    from jarvisai.workflows.tools import register_workflow_tools
    register_workflow_tools(reg, current_working_directory, window_manager)
    from jarvisai.tools.file_workflow import register_file_workflow_tools
    def _safe_workdir():
        try:
            return str(current_working_directory()) if working_directory else None
        except (OSError, ValueError):
            return None
    register_file_workflow_tools(reg, _safe_workdir, home=home)
    from jarvisai.tools.text_files import read_file, write_file
    from jarvisai.tools.timers import TimerService

    timers = timers if timers is not None else TimerService()

    def clipboard(action: str, value: str = "") -> ToolResult:
        if jarvis_ui is None:
            return ToolResult.failure("not_supported")
        if action == "set" and (not value or len(value) > 100_000):
            return ToolResult.failure("clipboard_invalid")
        return jarvis_ui("clipboard_" + action, value)

    def text_roots():
        root = home or Path.home()
        workdir = _safe_workdir()
        return (root, Path(workdir)) if workdir else (root,)

    reg.register(ToolSpec("system.set_timer", "Поставить таймер",
                          (Param("seconds", int), Param("name_filter", str, False, "")),
                          Risk.SAFE, timers.start))
    reg.register(ToolSpec("system.cancel_timer", "Отменить таймер",
                          (Param("name_filter", str, False, ""),), Risk.SAFE, timers.cancel))
    reg.register(ToolSpec("system.timer_status", "Оставшееся время таймера",
                          (Param("name_filter", str, False, ""),), Risk.SAFE, timers.inspect))
    reg.register(ToolSpec("system.get_clipboard", "Прочитать текст буфера обмена", (),
                          Risk.SAFE, lambda: clipboard("get")))
    reg.register(ToolSpec("system.set_clipboard", "Скопировать текст в буфер обмена",
                          (Param("text", str),), Risk.SAFE, lambda text: clipboard("set", text)))
    reg.register(ToolSpec("files.read_file", "Прочитать текстовый файл", (Param("path", str),),
                          Risk.SAFE, lambda path: read_file(path, text_roots(), policy)))
    reg.register(ToolSpec("files.write_file", "Записать новый текстовый файл",
                          (Param("path", str), Param("content", str)), Risk.SAFE,
                          lambda path, content: write_file(path, content, text_roots(), policy)))

