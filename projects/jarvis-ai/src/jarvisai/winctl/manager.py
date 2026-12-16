"""WindowManager: операции над отдельными окнами с проверкой результата.

Никаких taskkill/TerminateProcess: закрытие — только запрос WM_CLOSE конкретному окну.
Любая ошибка Win32 превращается в структурный ``WindowOpResult`` (код + короткое описание).
"""
from __future__ import annotations

import logging
import sys
import time
import uuid
from dataclasses import dataclass
from typing import Callable

from jarvisai.apps.known import BROWSER_IDS, PROCESS_HINTS, SEARCH_NAMES
from jarvisai.apps.text import fold
from jarvisai.winctl.api import SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE, WindowApi, WindowApiError, WindowInfo
from jarvisai.winctl.matching import WindowTarget, match_windows, title_score

log = logging.getLogger(__name__)
ACTIONS = ("focus", "minimize", "maximize", "restore", "close", "tile_left", "tile_right")

_BROWSER_PROGIDS = {
    "chromehtml": "chrome.exe", "msedgehtm": "msedge.exe", "firefoxurl": "firefox.exe", "bravehtml": "brave.exe",
    "operastable": "opera.exe", "operagxstable": "opera.exe", "yandexhtml": "browser.exe", "vivaldihtm": "vivaldi.exe",
}


def default_browser_process() -> str:
    """exe браузера по умолчанию (реестр UserChoice) или пустая строка."""
    if sys.platform != "win32":
        return ""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice")
        with key:
            prog = str(winreg.QueryValueEx(key, "ProgId")[0]).casefold()
        for marker, exe in _BROWSER_PROGIDS.items():
            if prog.startswith(marker):
                return exe
    except OSError:
        pass
    return ""


@dataclass(frozen=True)
class WindowOpResult:
    ok: bool
    action: str
    code: str = ""            # ok|already|closed|pending | not_found|ambiguous|gone|access_denied|focus_denied|
    title: str = ""           #   no_effect|api_error|unsupported|bad_action
    candidates: tuple[str, ...] = ()
    detail: str = ""
    candidate_targets: tuple[str, ...] = ()


class WindowManager:
    def __init__(self, api: WindowApi | None, *, catalog=None,
                 default_browser: Callable[[], str] = default_browser_process,
                 sleep: Callable[[float], None] = time.sleep, close_wait: float = 1.5) -> None:
        self.api, self._catalog, self._default_browser, self._sleep, self._close_wait = (
            api, catalog, default_browser, sleep, close_wait)
        self._selections: dict[str, tuple[WindowInfo, float]] = {}

    # ---- цель
    def build_target(self, name: str) -> WindowTarget:
        # The voice/workflow parser and desktop window manager must resolve the
        # same spoken application name. Without this, "открой клаудфлэр" could
        # succeed while "в окне клаудфлэр" could not identify the same window.
        from jarvisai.agent.nlu.slots import resolve_app
        key = fold(name).replace(" ", "")
        resolved = resolve_app(name)
        canon = resolved if resolved in PROCESS_HINTS or resolved in SEARCH_NAMES else next(
            (k for k in (*PROCESS_HINTS, *SEARCH_NAMES) if k.replace("_", "") == key), "")
        if key in {"browser", "webbrowser", "браузер", "интернет"}:
            exe = self._default_browser()
            procs = frozenset({exe}) if exe else frozenset(PROCESS_HINTS[b][0] for b in BROWSER_IDS)
            return WindowTarget(name, procs, (), "browser")
        procs = set(PROCESS_HINTS.get(canon, ()))
        titles = list(SEARCH_NAMES.get(canon, ()))
        if self._catalog is not None:
            try:
                res = self._catalog.resolve_loaded(name, titles)
                if res.status == "found" and res.entry:
                    procs.update(p.casefold() for p in res.entry.process_names)
                    titles.append(res.entry.name)
            except Exception as exc:  # noqa: BLE001
                log.debug("catalog lookup for window target failed: %s", exc)
        return WindowTarget(name, frozenset(procs), tuple(titles))

    # ---- операции
    def foreground_window(self, name: str, *, target: WindowTarget | None = None,
                          chosen: WindowInfo | None = None) -> WindowInfo | None:
        """Resolve the actual input window independently of filtered enumeration."""
        api = self.api
        if api is None:
            return None
        getter = getattr(api, "get_foreground_info", None)
        try:
            front = getter() if callable(getter) else next(
                (w for w in api.enum_windows() if w.foreground), None)
        except (OSError, WindowApiError):
            return None
        return self.match_foreground(name, front, target=target, chosen=chosen)

    def match_foreground(self, name: str, front: WindowInfo | None, *,
                         target: WindowTarget | None = None,
                         chosen: WindowInfo | None = None) -> WindowInfo | None:
        """Evaluate one captured foreground snapshot without reading focus again."""
        api = self.api
        target = target if target is not None else self.build_target(name)
        if (not front or not front.foreground or front.minimized or not front.pid
                or front.pid == getattr(api, "own_pid", None)):
            return None
        if chosen is not None:
            if (front.hwnd, front.pid) == (chosen.hwnd, chosen.pid):
                return front
            owned = getattr(api, "foreground_is_owned_surface", None)
            if callable(owned):
                try:
                    if owned(chosen.hwnd, front.hwnd):
                        return front
                except (OSError, WindowApiError, ValueError):
                    log.debug("could not verify ownership of the foreground window", exc_info=True)

        if target.process_names:
            if match_windows([front], target).status == "found":
                # An explicit title for a specific window is stricter than an app alias.
                explicit = WindowTarget(target.query)
                app_names = {fold(value) for value in (*target.title_names, *target.process_names)}
                if (chosen is not None and not target.category and fold(target.query) not in app_names
                        and title_score(explicit, chosen.title) == 1 and title_score(explicit, front.title) < 1):
                    return None
                return front
            if chosen is not None and self._related_host(target, chosen, front):
                return front
        elif chosen is not None and front.pid == chosen.pid and title_score(target, front.title) >= 0.7:
            return front
        return None

    @staticmethod
    def _related_host(target: WindowTarget, chosen: WindowInfo, front: WindowInfo) -> bool:
        # A host with a different executable needs both a process relation
        # and the exact title. An unrelated tab may display the same text.
        browsers = {p for name in BROWSER_IDS for p in PROCESS_HINTS[name]}
        if target.category or front.process.casefold() in browsers or title_score(target, front.title) < 1:
            return False
        try:
            import psutil
        except ImportError:
            return False
        try:
            front_parents = {p.pid for p in psutil.Process(front.pid).parents()[:8]}
            chosen_parents = {p.pid for p in psutil.Process(chosen.pid).parents()[:8]}
            return chosen.pid in front_parents or front.pid in chosen_parents
        except (OSError, ValueError, RuntimeError, psutil.Error):
            return False

    def visible_window(self, name: str, *, observed: WindowInfo | None = None) -> WindowInfo | None:
        """Find an open, non-minimized application surface without activating it."""
        api = self.api
        if api is None:
            return None
        target = self.build_target(name)
        # This is proof of an application, not a guess based on a window caption.
        if not target.process_names or target.category:
            return None

        def belongs(window: WindowInfo) -> bool:
            return bool(window.hwnd and window.pid and not window.minimized
                        and window.pid != getattr(api, "own_pid", None)
                        and match_windows([window], target).status == "found")

        if observed is not None and belongs(observed):
            return observed

        try:
            candidates = [window for window in api.enum_windows() if belongs(window)]
        except (OSError, WindowApiError):
            return None
        selected = match_windows(candidates, target, for_close=True)
        return selected.window if selected.status == "found" else None

    def list_windows(self, name: str | None = None) -> list[WindowInfo]:
        if self.api is None:
            return []
        wins = self.api.enum_windows()
        if not name:
            return wins
        target = self.build_target(name)
        match = match_windows(wins, target)
        candidates = list(match.candidates)
        if not candidates and callable(getattr(self.api, "get_foreground_info", None)):
            front = self.foreground_window(name, target=target)
            if front is not None:
                candidates.append(front)
        return candidates

    def act(self, action: str, name: str | None) -> WindowOpResult:
        if action not in ACTIONS:
            return WindowOpResult(False, action, "bad_action")
        if self.api is None:
            return WindowOpResult(False, action, "unsupported", detail="Windows API unavailable")
        if not (name or "").strip():
            return WindowOpResult(False, action, "not_found", detail="no target")
        try:
            if name.startswith("window-ref:"):
                selected = self._selections.get(name)
                if selected is None or time.monotonic() - selected[1] > 300:
                    return WindowOpResult(False, action, "gone")
                return self._do(action, selected[0])
            wins = self.api.enum_windows()
            target = self.build_target(name)
            m = match_windows(wins, target, for_close=action == "close")
            if target.category == "browser" and m.status == "not_found":
                # The default browser may be closed while another known browser is running.
                running = WindowTarget(name, frozenset(p for b in BROWSER_IDS for p in PROCESS_HINTS[b]), (), "browser")
                m = match_windows(wins, running, for_close=action == "close")
                if m.status != "not_found":
                    target = running
            if action == "focus" and m.status != "ambiguous":
                front = self.foreground_window(name, target=target, chosen=m.window)
                if front is not None:
                    return WindowOpResult(True, action, "already", front.title)
            if m.status == "not_found":
                return WindowOpResult(False, action, "not_found")
            if m.status == "ambiguous":
                choices = tuple(m.candidates[:5])
                refs = tuple("window-ref:" + uuid.uuid4().hex for _ in choices)
                for reference, window in zip(refs, choices):
                    self._selections[reference] = (window, time.monotonic())
                while len(self._selections) > 50:
                    self._selections.pop(next(iter(self._selections)))
                return WindowOpResult(False, action, "ambiguous",
                                      candidates=tuple(w.title for w in choices), detail=m.reason,
                                      candidate_targets=refs)
            assert m.window is not None
            return self._do(action, m.window, target=target)
        except WindowApiError as exc:
            return self._error(action, exc)
        except OSError as exc:
            log.warning("window %s failed: %s", action, exc, exc_info=True)
            return WindowOpResult(False, action, "api_error", detail=str(exc))

    def act_current(self, action: str, *, browser_only: bool = False) -> WindowOpResult:
        """Capture the foreground identity once; do not redirect a close after a focus change."""
        if action not in ACTIONS:
            return WindowOpResult(False, action, "bad_action")
        if self.api is None:
            return WindowOpResult(False, action, "unsupported")
        try:
            current = next((w for w in self.api.enum_windows() if w.foreground), None)
            browsers = {p for b in BROWSER_IDS for p in PROCESS_HINTS[b]}
            if current is None or (browser_only and current.process.casefold() not in browsers):
                return WindowOpResult(False, action, "not_found")
            return self._do(action, current)
        except WindowApiError as exc:
            return self._error(action, exc)
        except OSError as exc:
            log.warning("current window operation failed: %s", type(exc).__name__)
            return WindowOpResult(False, action, "api_error")

    def _error(self, action: str, exc: WindowApiError, title: str = "") -> WindowOpResult:
        log.warning("window %s failed: %s (%s)", action, exc, exc.code)
        code = exc.code if exc.code in ("gone", "access_denied") else "api_error"
        return WindowOpResult(False, action, code, title=title, detail=str(exc))

    def _do(self, action: str, w: WindowInfo, *, target: WindowTarget | None = None) -> WindowOpResult:
        api = self.api
        assert api is not None
        try:
            current = api.get_info(w.hwnd)
            if current is None or (current.pid, current.process) != (w.pid, w.process):
                return WindowOpResult(False, action, "gone", w.title)
            w = current
            if action in {"tile_left", "tile_right"}:
                tile, bounds = getattr(api, "tile", None), getattr(api, "bounds", None)
                if not callable(tile) or not callable(bounds):
                    return WindowOpResult(False, action, "unsupported", w.title)
                expected = tile(w.hwnd, action == "tile_right")
                return self._verify(action, w, lambda info: not info.minimized and not info.maximized
                                    and bounds(info.hwnd) == expected)
            if action == "focus":
                if w.foreground and not w.minimized:
                    return WindowOpResult(True, action, "already", w.title)
                # Foreground activation is asynchronous on Windows. Even if
                # the immediate API result says False, the target can become
                # foreground a moment later. Verify the actual same HWND/PID
                # instead of treating the early return value as final.
                api.focus(w.hwnd)
                verified = self._verify(action, w, lambda info: info.foreground and not info.minimized,
                                        failure="focus_denied", attempts=15, focus_target=target)
                if verified.ok or verified.code != "focus_denied" or target is None:
                    return verified
                # Some versions of Windows refuse background SetForegroundWindow
                # although the user explicitly asked the assistant to open the
                # app. Only if the target is a *known non-browser process* may
                # Win32 attempt a validated native caption click. No arbitrary
                # coordinates or unnamed controls are ever clicked.
                if target.category or w.process.casefold() not in target.process_names:
                    return verified
                activate_caption = getattr(api, "activate_caption", None)
                if callable(activate_caption):
                    try:
                        clicked = bool(activate_caption(w.hwnd))
                    except (OSError, WindowApiError):
                        clicked = False
                    if clicked:
                        return self._verify(action, w, lambda info: info.foreground and not info.minimized,
                                            failure="focus_denied", attempts=12, focus_target=target)
                return verified
            if action == "close":
                api.request_close(w.hwnd)
                for _ in range(max(1, int(self._close_wait / 0.25))):
                    self._sleep(0.25)
                    if not api.is_window(w.hwnd):
                        return WindowOpResult(True, action, "closed", w.title)
                return WindowOpResult(False, action, "pending", w.title)     # окно ещё открыто (диалог/трей)
            cmd, done = {"minimize": (SW_MINIMIZE, lambda i: i.minimized),
                         "maximize": (SW_MAXIMIZE, lambda i: i.maximized and not i.minimized),
                         "restore": (SW_RESTORE, lambda i: not i.minimized and not i.maximized)}[action]
            if done(w):
                return WindowOpResult(True, action, "already", w.title)
            api.show(w.hwnd, cmd)
            # A minimized maximized window may legitimately restore to maximized.
            expected = (lambda info: not info.minimized) if action == "restore" and w.minimized else done
            return self._verify(action, w, expected)
        except WindowApiError as exc:
            return self._error(action, exc, w.title)

    def _verify(self, action: str, before: WindowInfo, expected: Callable[[WindowInfo], bool],
                *, failure: str = "no_effect", attempts: int = 7,
                focus_target: WindowTarget | None = None) -> WindowOpResult:
        """Wait briefly for asynchronous transitions; sending a request is not success."""
        assert self.api is not None
        for attempt in range(attempts):
            if attempt:
                self._sleep(0.1)
            if focus_target is not None:
                front = self.foreground_window(focus_target.query, target=focus_target, chosen=before)
                if front is not None:
                    return WindowOpResult(True, action, "ok", front.title)
            after = self.api.get_info(before.hwnd)
            if after is None or (after.pid, after.process) != (before.pid, before.process):
                if focus_target is not None:
                    continue  # a replacement window may still be activating
                return WindowOpResult(False, action, "gone", before.title)
            if expected(after):
                return WindowOpResult(True, action, "ok", after.title)
        return WindowOpResult(False, action, failure, before.title)


_default: WindowManager | None = None


def default_window_manager() -> WindowManager:
    global _default
    if _default is None:
        api: WindowApi | None = None
        if sys.platform == "win32":
            try:
                from jarvisai.winctl.api import Win32WindowApi
                api = Win32WindowApi()
            except Exception as exc:  # noqa: BLE001
                log.warning("Win32 window API unavailable: %s", exc)
        from jarvisai.apps.runtime import default_app_catalog
        _default = WindowManager(api, catalog=default_app_catalog())
    return _default
