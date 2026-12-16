"""Безопасный адаптер Windows UI Automation.

Работает по именам и AutomationId контролов, а не по координатам экрана.
Значения полей и содержимое окон не читаются при инспекции, чтобы случайно не
передавать пароли, сообщения и личные данные в контекст Jarvis Core.
"""
from __future__ import annotations

import re
import sys
import time
import hashlib
from functools import wraps
from typing import Any, Callable, Iterable

from jarvisai.apps.known import SEARCH_NAMES
from jarvisai.core.types import ToolResult


_CONTROL_TYPES = {
    "button": "button", "кнопка": "button", "edit": "edit", "поле": "edit",
    "textbox": "edit", "check box": "checkbox", "checkbox": "checkbox",
    "переключатель": "checkbox", "tab": "tabitem", "вкладка": "tabitem",
    "tabitem": "tabitem", "combo box": "combobox", "combobox": "combobox",
    "список": "list", "list": "list", "menu item": "menuitem", "пункт меню": "menuitem",
    "hyperlink": "hyperlink", "ссылка": "hyperlink", "list item": "listitem",
    "split button": "splitbutton", "tree item": "treeitem",
}
_ACTIONABLE_CONTROL_TYPES = {
    "button", "checkbox", "radiobutton", "tabitem", "menuitem", "listitem",
    "treeitem", "hyperlink", "splitbutton", "combobox",
}


def _normal(value: Any) -> str:
    text = str(value or "").casefold().strip()
    text = re.sub(r"(?:control)$", "", text)
    return re.sub(r"\s+", " ", text)

# Spoken Russian/English element names are often translated differently by applications.
# Keep this mapping conservative and use it only after exact-name lookup fails.
_ELEMENT_ALIASES: dict[str, tuple[str, ...]] = {
    "настройки": ("settings", "preferences", "options", "configuration"),
    "параметры": ("settings", "preferences", "options"),
    "сохранить": ("save", "apply"),
    "отмена": ("cancel", "back"),
    "применить": ("apply", "save"),
    "поиск": ("search", "find"),
    "найти": ("search", "find"),
    "файл": ("file",),
    "правка": ("edit",),
    "вид": ("view",),
    "справка": ("help",),
    "домой": ("home",),
    "главная": ("home", "main"),
    "закрыть": ("close",),
    "далее": ("next", "continue"),
    "назад": ("back", "previous"),
    "войти": ("sign in", "log in"),
    "выход": ("sign out", "log out", "exit"),
    "удалить": ("delete", "remove"),
    "обновить": ("refresh", "reload", "update"),
}

def _element_candidates(value: str) -> set[str]:
    wanted = _normal(value)
    candidates = {wanted}
    for source, aliases in _ELEMENT_ALIASES.items():
        if wanted == source or wanted in aliases:
            candidates.add(source)
            candidates.update(aliases)
    return {item for item in candidates if item}


def _safe_attr(control: Any, name: str, default: Any = "") -> Any:
    try:
        value = getattr(control, name, default)
        return value() if callable(value) and name.startswith("Get") else value
    except Exception:
        return default


class _WindowMissing(LookupError):
    pass


class _ElementMissing(LookupError):
    pass


def _observed(probe: Callable[[], bool], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while not probe():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.1, remaining))
    return True


def _state(pattern: Any, attribute: str) -> Any:
    value = _safe_attr(pattern, attribute, None)
    return getattr(value, "value", value)


def _uia_thread(method: Callable[..., ToolResult]) -> Callable[..., ToolResult]:
    """Run one complete UIA operation in an initialized COM/UIA context.

    CoreRunner executes tools on a dedicated worker thread. The uiautomation
    package requires UIAutomationInitializerInThread on every thread that
    touches UIA, and UIA Control objects must be created and consumed in that
    same thread. Never pass controls between calls or threads.
    """
    @wraps(method)
    def wrapped(self: "WindowsUIAutomation", *args: Any, **kwargs: Any) -> ToolResult:
        self._tree_errors = []
        try:
            api = self._api()
            initializer = getattr(api, "UIAutomationInitializerInThread", None)
            if callable(initializer):
                with initializer():
                    return method(self, *args, **kwargs)

            # Compatibility fallback for package builds exposing the explicit
            # initialize/uninitialize functions but not the context manager.
            initialize = getattr(api, "InitializeUIAutomationInCurrentThread", None)
            uninitialize = getattr(api, "UninitializeUIAutomationInCurrentThread", None)
            if callable(initialize):
                initialize()
                try:
                    return method(self, *args, **kwargs)
                finally:
                    if callable(uninitialize):
                        uninitialize()
            return method(self, *args, **kwargs)
        except ImportError as exc:
            return ToolResult.failure(
                "dependency_missing",
                f"Не установлен пакет uiautomation. Выполни в C:\\JarvisAI: "
                f".venv\\Scripts\\python.exe -m pip install -r requirements.txt ({exc})",
            )
        except Exception as exc:
            return ToolResult.failure("ui_automation_error", f"{type(exc).__name__}: {exc}")
    return wrapped


class WindowsUIAutomation:
    """Доступ к foreground window либо окну, выбранному по части заголовка."""

    def __init__(self, automation: Any | None = None, *, max_nodes: int = 1600, max_depth: int = 12,
                 visual_text_reader: Callable[[int, str], bool | None] | None = None,
                 bindings: Any | None = None, screen: Any | None = None,
                 window_manager: Any | None = None) -> None:
        self._native = automation is None
        self._window_manager = window_manager
        self._visual_text_reader = visual_text_reader
        self._bindings = bindings
        self._screen = screen      # injectable platform layer (tests); defaults to _WinScreen()
        self._automation = automation
        self.max_nodes = max(20, min(int(max_nodes), 4000))
        self.max_depth = max(1, min(int(max_depth), 16))
        self._tree_errors: list[str] = []

    def _api(self) -> Any:
        if sys.platform != "win32":
            raise RuntimeError("Windows UI Automation доступен только в Windows")
        if self._automation is None:
            try:
                import uiautomation as auto
            except ImportError as exc:
                raise ImportError("не установлен пакет uiautomation") from exc
            self._automation = auto
        return self._automation

    def _children(self, control: Any) -> list[Any]:
        try:
            children = control.GetChildren()
            return list(children or [])
        except Exception as exc:
            # Keep walking other branches, but do not silently report an empty
            # interface when UIA itself failed to enumerate its tree.
            self._tree_errors.append(f"{type(exc).__name__}: {exc}"[:240])
            return []

    def _window(self, title: str = "") -> Any:
        api = self._api()
        if not title:
            getter = getattr(api, "GetForegroundControl", None)
            control = getter() if callable(getter) else None
            if control is None:
                raise RuntimeError("не удалось определить активное окно")
            return control
        # Resolve spoken names using exactly the same parser as app.open and
        # workflow.check_app (Russian/English aliases, not just window titles).
        from jarvisai.agent.nlu.slots import resolve_app
        canonical = resolve_app(title)
        wanted = _normal(title)
        known_names = SEARCH_NAMES.get(canonical, ())
        aliases = {_normal(x) for x in (*known_names, canonical.replace("_", " ")) if x}
        aliases.discard("")
        from_handle = getattr(api, "ControlFromHandle", None)
        manager = self._window_manager
        if manager is None and self._native:
            from jarvisai.winctl.manager import default_window_manager
            manager = default_window_manager()
        verified = None
        if callable(from_handle) and manager is not None:
            front = manager.foreground_window(title)
            if front is None and callable(open_window := getattr(manager, "visible_window", None)):
                front = open_window(title)
            if front is not None:
                candidate = from_handle(front.hwnd)
                if (int(_safe_attr(candidate, "NativeWindowHandle", 0) or 0) == front.hwnd
                        and int(_safe_attr(candidate, "ProcessId", 0) or 0) == front.pid):
                    verified = candidate
                    if known_names and _normal(_safe_attr(verified, "Name", "")) in aliases | {wanted}:
                        return verified
        # An alias such as "cloudflare" must not make a browser tab named
        # "Cloudflare documentation - Yandex" look like the desktop client.
        # First accept precise window names; use process verification for
        # partial matches when an application is known.
        windows = self._children(api.GetRootControl())
        # Recognizable process identity is stronger than window title. Browser
        # tabs/documents must never impersonate a named desktop application.
        from jarvisai.apps.known import PROCESS_HINTS
        expected = {p.casefold() for p in PROCESS_HINTS.get(canonical, ())}

        def process_identity(control: Any) -> bool | None:
            if not expected:
                return None
            pid = int(_safe_attr(control, "ProcessId", 0) or 0)
            if not pid:
                return None
            try:
                import psutil
            except ImportError:
                return None
            try:
                return psutil.Process(pid).name().casefold() in expected
            except (psutil.Error, OSError, ValueError):
                # UIA can expose a stale PID or one owned by another session.
                return None

        exact = [c for c in windows
                 if _normal(_safe_attr(c, "Name", "")) in (aliases | {wanted})
                 and process_identity(c) is not False]
        if verified is not None and (not exact or any(
            _safe_attr(c, "NativeWindowHandle", 0) == front.hwnd for c in exact
        )):
            return verified
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            raise LookupError(f"найдено несколько окон с названием: {title}")

        def title_matches(c: Any) -> bool:
            name = _normal(_safe_attr(c, "Name", ""))
            # Word boundaries, not arbitrary substrings ("warp" != "warped").
            forms = aliases | {wanted}
            return any(len(form) >= 3 and re.search(r"(?<!\w)" + re.escape(form) + r"(?!\w)", name)
                       for form in forms if form)

        matches = [c for c in windows if title_matches(c)]
        if expected:
            # Partial matches are allowed only when the OS verifies which
            # process owns them (avoids "Cloudflare guide - browser" matches).
            matches = [c for c in matches if process_identity(c) is True]
        if not matches:
            if self._tree_errors:
                raise RuntimeError("не удалось прочитать список окон UI Automation: " + self._tree_errors[0])
            raise _WindowMissing(f"окно не найдено: {title}")
        if len(matches) > 1:
            raise LookupError(f"найдено несколько окон с названием: {title}")
        return matches[0]

    def _walk(self, root: Any, *, require_complete: bool = False,
              skip_descendants: Callable[[Any], bool] | None = None) -> Iterable[Any]:
        stack: list[tuple[Any, int]] = [(root, 0)]
        seen = 0
        while stack and seen < self.max_nodes:
            control, depth = stack.pop()
            seen += 1
            yield control
            if skip_descendants is not None and skip_descendants(control):
                continue
            if depth < self.max_depth:
                children = self._children(control)
                for child in reversed(children):
                    stack.append((child, depth + 1))
            elif require_complete and self._children(control):
                self._tree_errors.append("достигнут предел вложенности")
        if require_complete and stack:
            self._tree_errors.append("достигнут предел числа элементов")

    @staticmethod
    def _control_type(control: Any) -> str:
        raw = _normal(_safe_attr(control, "ControlTypeName", ""))
        raw = raw.removesuffix("control")
        return _CONTROL_TYPES.get(raw, raw)

    def _find(self, root: Any, element: str, control_type: str = "", *,
              exact: bool = False, require_complete: bool = False) -> Any:
        wanted = _normal(element)
        if not wanted:
            raise ValueError("не указано имя элемента интерфейса")
        wanted_type = _CONTROL_TYPES.get(_normal(control_type), _normal(control_type)) if control_type else ""
        candidates = _element_candidates(wanted)
        matches: list[tuple[int, Any]] = []
        for control in self._walk(root, require_complete=require_complete):
            name = _normal(_safe_attr(control, "Name", ""))
            auto_id = _normal(_safe_attr(control, "AutomationId", ""))
            ctype = self._control_type(control)
            if wanted_type and ctype != wanted_type:
                continue
            actionable_bonus = 2 if ctype in _ACTIONABLE_CONTROL_TYPES else 0
            if name in candidates or auto_id in candidates:
                exact_bonus = 1 if name == wanted or auto_id == wanted else 0
                offscreen_penalty = 1 if bool(_safe_attr(control, "IsOffscreen", False)) else 0
                matches.append((4 + actionable_bonus + exact_bonus - offscreen_penalty, control))
            elif not exact and len(wanted) >= 3 and any(candidate in name or candidate in auto_id
                                          for candidate in candidates if len(candidate) >= 3):
                offscreen_penalty = 1 if bool(_safe_attr(control, "IsOffscreen", False)) else 0
                matches.append((1 + actionable_bonus - offscreen_penalty, control))
        if not matches:
            if self._tree_errors:
                raise RuntimeError("не удалось полностью прочитать дерево интерфейса: " + self._tree_errors[0])
            raise _ElementMissing(f"элемент интерфейса не найден: {element}")
        best = max(score for score, _ in matches)
        best_matches = [c for score, c in matches if score == best]
        if len(best_matches) != 1:
            raise LookupError(f"элемент неоднозначен: {element}; уточни название или тип")
        return best_matches[0]

    @staticmethod
    def _rectangle(control: Any) -> tuple[int, int, int, int] | None:
        rect = _safe_attr(control, "BoundingRectangle", None)
        if rect is None:
            return None
        left, top, right, bottom = (int(_safe_attr(rect, edge, 0) or 0)
                                    for edge in ("left", "top", "right", "bottom"))
        return (left, top, right, bottom) if right > left and bottom > top else None

    @_uia_thread
    def read_region(self, region: str, numbers: bool = False, window: str = "") -> ToolResult:
        root = self._window(window)
        hwnd = int(_safe_attr(root, "NativeWindowHandle", 0) or 0)
        foreground = self._window()
        if not hwnd or hwnd != int(_safe_attr(foreground, "NativeWindowHandle", 0) or 0):
            return ToolResult.failure("focus_denied")
        bounds = self._rectangle(root)
        labels = []
        if bounds:
            left, top, right, bottom = bounds
            width, height = right - left, bottom - top
            x = right - width * .35 if region.endswith("_right") else left
            y = bottom - height * .30 if region.startswith("bottom_") else top
            for control in self._walk(root):
                if (self._control_type(control) not in {"text", "heading"}
                        or _safe_attr(control, "IsPassword", False)
                        or _safe_attr(control, "IsOffscreen", False)):
                    continue
                rect = self._rectangle(control)
                if rect and x <= rect[0] and rect[2] <= x + width * .35 and y <= rect[1] and rect[3] <= y + height * .30:
                    label = str(_safe_attr(control, "Name", "")).strip()[:120]
                    if label:
                        labels.append((rect[1], rect[0], label))

        def candidates(lines: Iterable[str]) -> list[str]:
            items = [value for line in lines for value in (
                re.findall(r"(?<!\w)[−+-]?\d+(?:[.,]\d+)?%?(?!\w)", line) if numbers else [line])]
            return list(dict.fromkeys(items))[:5]

        values = candidates(item[2] for item in sorted(labels))
        source = "uia"
        if not values:
            from jarvisai.vision.visible_text import read_window_corner
            values = candidates(read_window_corner(hwnd, region))
            source = "ocr"
        if int(_safe_attr(self._window(), "NativeWindowHandle", 0) or 0) != hwnd:
            return ToolResult.failure("focus_denied")
        if not values:
            return ToolResult.failure("screen_unreadable")
        return ToolResult.success("screen_read", values=values, numbers=numbers, source=source)

    def _ordinal(self, index: int, control_type: str, window: str, bound: int = 0):
        root = self._api().ControlFromHandle(bound) if bound else self._window(window)
        hwnd = int(_safe_attr(root, "NativeWindowHandle", 0) or 0)
        if not hwnd or hwnd != (bound or int(_safe_attr(self._window(), "NativeWindowHandle", 0) or 0)):
            return ToolResult.failure("focus_denied"), None, None
        roles = ({"listitem", "menuitem", "treeitem"} if control_type == "item"
                 else {control_type} if control_type else _ACTIONABLE_CONTROL_TYPES | {"edit", "heading", "text"})
        controls = []
        for control in self._walk(root, require_complete=True):
            kind = self._control_type(control)
            if (kind not in roles or _safe_attr(control, "IsPassword", False)
                    or _safe_attr(control, "IsOffscreen", True)):
                continue
            name = str(_safe_attr(control, "Name", "") or "").strip()[:120]
            rect = self._rectangle(control)
            if name and rect:
                controls.append((rect, kind, name, control))
        if self._tree_errors:
            return ToolResult.failure("ordinal_unconfirmed"), None, None
        controls.sort(key=lambda item: (item[0][1], item[0][0]))
        if not 1 <= index <= len(controls):
            return ToolResult.failure("ordinal_missing", count=len(controls)), None, None
        rect, kind, name, target = controls[index - 1]
        if any(other[0][:2] == rect[:2] for i, other in enumerate(controls) if i != index - 1):
            return ToolResult.failure("ordinal_unconfirmed"), None, None
        identity = (_safe_attr(target, "GetRuntimeId", None), hwnd, _safe_attr(root, "ProcessId", 0),
                    rect, kind, name, _safe_attr(target, "AutomationId", ""))
        key = hashlib.sha256(repr(identity).encode()).hexdigest()
        result = ToolResult.success("ordinal_observed", index=index, name=name, control_type=kind,
                                    window=str(_safe_attr(root, "Name", "") or "")[:120],
                                    identity=key, handle=str(hwnd))
        return result, root, target

    @_uia_thread
    def ordinal_item(self, index: int, control_type: str = "", window: str = "") -> ToolResult:
        return self._ordinal(index, control_type, window)[0]

    @_uia_thread
    def ordinal_invoke(self, index: int, control_type: str, window: str, identity: str, name: str,
                       handle: str) -> ToolResult:
        if not handle.isdecimal() or not 0 < int(handle) < 2 ** 64:
            return ToolResult.failure("invalid_args")
        result, root, target = self._ordinal(index, control_type, window, bound=int(handle))
        if not result.ok or result.data["identity"] != identity or result.data["name"] != name:
            return ToolResult.failure("ordinal_unconfirmed")
        return self._invoke_control(root, target, name)

    @_uia_thread
    def inspect(self, window: str = "") -> ToolResult:
        try:
            root = self._window(window)
            elements = []
            for control in self._walk(root):
                name = str(_safe_attr(control, "Name", "") or "").strip()
                ctype = self._control_type(control)
                if _safe_attr(control, "IsPassword", False):
                    continue
                if not name or ctype not in {"text", "hyperlink", "heading", "button", "edit", "checkbox", "radiobutton", "tabitem",
                                             "combobox", "list", "listitem", "menuitem", "treeitem",
                                             "slider", "progressbar"}:
                    continue
                offscreen = bool(_safe_attr(control, "IsOffscreen", False))
                if offscreen and ctype in {"text", "heading"}:
                    continue
                elements.append({
                    "name": name[:120], "type": ctype,
                    "automation_id": str(_safe_attr(control, "AutomationId", "") or "")[:100],
                    "enabled": bool(_safe_attr(control, "IsEnabled", True)),
                    "offscreen": offscreen,
                })
                if len(elements) >= 60:
                    break
            if not elements and self._tree_errors:
                return ToolResult.failure(
                    "ui_tree_read_failed",
                    "Не удалось прочитать дерево элементов окна: " + self._tree_errors[0],
                    window=str(_safe_attr(root, "Name", "")), tree_errors=self._tree_errors[:5],
                )
            return ToolResult.success("ui_inspected", window=str(_safe_attr(root, "Name", "")),
                                      process_id=int(_safe_attr(root, "ProcessId", 0) or 0),
                                      elements=elements, truncated=len(elements) >= 60,
                                      tree_warnings=self._tree_errors[:5])
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))
        except Exception as exc:
            return ToolResult.failure("ui_automation_error", f"{type(exc).__name__}: {exc}")

    @_uia_thread
    def find(self, element: str, window: str = "", present: bool = True) -> ToolResult:
        def observed() -> bool:
            root = self._window(window)
            try:
                control = self._find(root, element, exact=True, require_complete=not present)
            except _ElementMissing:
                return not present
            return bool(not _safe_attr(control, "IsOffscreen", False)) == present

        try:
            if _observed(observed, 2.0):
                return ToolResult.success("ui_element_checked", element=element, present=present, window=window)
            return ToolResult.failure("ui_unconfirmed", element, element=element)
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))

    def _visual_observation(self, root: Any, element: str, window: str = ""):
        """Tri-state OCR observation of a text label (never guesses absence)."""
        from jarvisai.vision.tristate import Tri
        from jarvisai.vision.visible_text import TextObservation, observe_visible_text
        hwnd = int(_safe_attr(root, "NativeWindowHandle", 0) or 0)
        try:
            if self._visual_text_reader is not None:
                seen = self._visual_text_reader(hwnd, element)
                return TextObservation(Tri.from_bool(seen), "ocr", "injected")
            observation = observe_visible_text(hwnd, element)
            if window and observation.reason == "window_not_foreground":
                # Reading a named app is an explicit request to inspect it.
                # Focus only the verified window, then recheck its identity;
                # a denied focus must remain UNKNOWN, not become FALSE.
                from jarvisai.winctl.manager import default_window_manager
                from jarvisai.agent.nlu.slots import resolve_app
                manager = self._window_manager or default_window_manager()
                outcome = manager.act("focus", resolve_app(window))
                if outcome.ok:
                    focused = self._window(window)
                    handle = int(_safe_attr(focused, "NativeWindowHandle", 0) or 0)
                    if handle:
                        # The capture layer checks that the resolved handle is still in front.
                        observation = observe_visible_text(handle, element)
            return observation
        except (OSError, ValueError, ImportError):
            return TextObservation(Tri.UNKNOWN, "ocr", "capture_failed")

    def _visual_text(self, root: Any, element: str) -> bool | None:
        """Backward compatible bool/None view of ``_visual_observation``."""
        return self._visual_observation(root, element).state.to_bool()

    @staticmethod
    def _ocr_issue(reason: str = "") -> str:
        from jarvisai.vision.visible_text import ocr_status
        specific = {
            "window_not_foreground": "Окно не на переднем плане: выведи его вперёд, чтобы прочитать текст.",
            "window_minimized": "Окно свёрнуто: разверни его, чтобы прочитать текст.",
            "low_quality": "Текст окна распознан недостаточно уверенно, поэтому отсутствие надписи не доказано.",
            "near_miss": "Распознан похожий, но не совпавший текст: состояние неоднозначно.",
            "conflicting_evidence": "На экране одновременно найдены противоречивые статусы: состояние неоднозначно.",
            "window_size_unsupported": "Размер окна не позволяет безопасно прочитать текст.",
            "absence_not_inferred": "Режим strict: отсутствие надписи не выводится из результата OCR.",
        }
        if reason in specific:
            return specific[reason]
        status = ocr_status()
        if status["reason"] == "not_installed":
            return ("Текст недоступен через UI Automation. Локальный OCR не найден. JarvisAI подготовит его "
                    "автоматически при запуске; вручную: .venv\\Scripts\\python.exe -m jarvisai.vision.ocr_setup "
                    "--repair (или scripts\\setup_ocr_windows.ps1).")
        if status["reason"] == "language_data_missing":
            return ("OCR найден, но языковые данные eng/rus отсутствуют. Запусти "
                    "python -m jarvisai.vision.ocr_setup --repair.")
        return ("Не удалось достоверно прочитать текст текущего окна. "
                "Убедись, что окно видно и не перекрыто другими окнами; запусти scripts\\ocr_selftest.py.")

    def _state_result(self, element: str, window: str, observation) -> ToolResult:
        """Convert a tri-state observation to a tool result (UNKNOWN is a failure)."""
        from jarvisai.vision.tristate import Tri
        if observation.state is Tri.UNKNOWN:
            return ToolResult.failure("ui_unconfirmed", self._ocr_issue(observation.reason),
                                      state="unknown", reason=observation.reason)
        return ToolResult.success("ui_element_state", exists=observation.state is Tri.TRUE,
                                  state=observation.state.value, element=element, window=window,
                                  source=observation.source, evidence=observation.reason)

    @_uia_thread
    def element_state(self, element: str, window: str = "", control_type: str = "") -> ToolResult:
        """Tri-state visible-element predicate, with optional local text OCR.

        No inferred connection status from a missing Connect/Disconnect button.
        Text OCR is read-only and only enabled for an explicit text/indicator
        condition. Failure to inspect a custom UI is *unknown*, not absence.
        """
        try:
            root = self._window(window)
            text_requested = _normal(control_type) == "text"
            children = self._children(root)
            if not children:
                if text_requested:
                    return self._state_result(element, window, self._visual_observation(root, element, window))
                return ToolResult.failure("ui_unconfirmed", "В окне нет доступного дерева элементов.", state="unknown")
            try:
                control = self._find(root, element, "" if text_requested else control_type,
                                     exact=True, require_complete=True)
            except _ElementMissing:
                if text_requested:
                    # Not in the accessibility tree: ask the visual layer. UNKNOWN stays UNKNOWN.
                    return self._state_result(element, window, self._visual_observation(root, element, window))
                if self._tree_errors:
                    return ToolResult.failure("ui_tree_read_failed", "Не удалось подтвердить состояние интерфейса.",
                                              state="unknown")
                return ToolResult.success("ui_element_state", exists=False, state="false", element=element,
                                          window=window, source="uia", evidence="complete_tree_absent")
            if self._tree_errors:
                return ToolResult.failure("ui_tree_read_failed", "Не удалось подтвердить состояние интерфейса.",
                                          state="unknown")
            visible = not bool(_safe_attr(control, "IsOffscreen", False))
            if text_requested and not visible:
                return self._state_result(element, window, self._visual_observation(root, element, window))
            return ToolResult.success("ui_element_state", exists=visible, state="true" if visible else "false",
                                      element=element, window=window, source="uia", evidence="element_found")
        except _WindowMissing as exc:
            return ToolResult.failure("not_found", str(exc), state="unknown")
        except LookupError as exc:
            return ToolResult.failure("ambiguous", str(exc), state="unknown")
        except (RuntimeError, ValueError) as exc:
            return ToolResult.failure("ui_unconfirmed", str(exc))


    # ---- graphic buttons without an accessible name ------------------------------------------
    def _binding_store(self):
        if self._bindings is None:
            from jarvisai.ui_automation.visual_buttons import BindingStore
            self._bindings = BindingStore()
        return self._bindings

    def _platform(self):
        if self._screen is None:
            self._screen = _WinScreen()
        return self._screen

    @_uia_thread
    def verify_bound(self, element: str, window: str = "") -> ToolResult:
        """Diagnose a saved graphic binding without moving or clicking the mouse."""
        from jarvisai.ui_automation import visual_buttons as vb
        try:
            root = self._window(window)
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))
        hwnd = int(_safe_attr(root, "NativeWindowHandle", 0) or 0)
        screen = self._platform()
        info = screen.window_info(hwnd)
        if info is None:
            return ToolResult.failure("ui_unconfirmed", "Не удалось определить окно приложения.")
        candidates = self._binding_store().find(element, info["app_key"], info["window_class"])
        if not candidates:
            return ToolResult.failure("binding_missing", f"Привязка кнопки не найдена: {element}")
        if len(candidates) != 1:
            return ToolResult.failure("ambiguous", "Несколько графических привязок для одной команды.")
        capture, reason = screen.capture(hwnd)
        if capture is None:
            return ToolResult.failure("ui_unconfirmed", self._ocr_issue(reason))
        match = vb.locate(vb.to_gray(capture.rgb, capture.size), candidates[0])
        if match.status != "found":
            return ToolResult.failure(match.status, "Не удалось уверенно найти кнопку на текущем экране.",
                                      confidence=match.distance)
        x, y = capture.bounds[0] + match.center[0], capture.bounds[1] + match.center[1]
        if not screen.point_belongs_to(hwnd, x, y):
            return ToolResult.failure("focus_denied", "Кнопка перекрыта другим окном.")
        return ToolResult.success("ui_button_located", element=element,
                                  confidence=match.distance, center=(x, y), clicked=False)

    @_uia_thread
    def click_bound(self, element: str, window: str = "") -> ToolResult:
        """Click a user-bound graphic button after re-locating and verifying it.

        Never clicks on a missing/ambiguous match, in a window that is not in
        the foreground, or when another window covers the target point. The
        click only counts as done when the window visibly changed or the bound
        expected text appeared.
        """
        from jarvisai.ui_automation import visual_buttons as vb
        from jarvisai.vision.tristate import Tri
        try:
            root = self._window(window)
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))
        hwnd = int(_safe_attr(root, "NativeWindowHandle", 0) or 0)
        screen = self._platform()
        info = screen.window_info(hwnd)
        if info is None:
            return ToolResult.failure("binding_missing", "Нет данных об окне для графической кнопки.")
        bindings = self._binding_store().find(element, info["app_key"], info["window_class"])
        if not bindings:
            return ToolResult.failure("binding_missing", f"Привязка графической кнопки не найдена: {element}")
        if len(bindings) > 1:
            return ToolResult.failure("ambiguous", f"Несколько привязок для «{element}»: уточни приложение.")
        binding = bindings[0]
        capture, reason = screen.capture(hwnd)
        if capture is None:
            return ToolResult.failure("focus_denied" if reason.startswith("window_") else "ui_unconfirmed",
                                      self._ocr_issue(reason))
        gray = vb.to_gray(capture.rgb, capture.size)
        match = vb.locate(gray, binding)
        if match.status == "ambiguous":
            return ToolResult.failure("ambiguous", "Кнопка найдена в нескольких местах: клик не выполнен.")
        if match.status != "found":
            return ToolResult.failure("not_found", "Привязанная кнопка не найдена в окне (изменился вид или раскладка).")
        left, top = capture.bounds[0], capture.bounds[1]
        x, y = left + match.center[0], top + match.center[1]
        if not screen.point_belongs_to(hwnd, x, y):
            return ToolResult.failure("focus_denied", "Точка кнопки перекрыта другим окном: клик не выполнен.")
        # Record a second baseline before clicking. A button may animate even
        # without interaction; the post-click change must exceed this noise.
        bw = max(8, round((binding.rect[2] - binding.rect[0]) * gray.shape[1]))
        bh = max(8, round((binding.rect[3] - binding.rect[1]) * gray.shape[0]))
        baseline_noise = 0.0
        background_animated = False
        try:
            time.sleep(0.12)
            steady, _ = screen.capture(hwnd)
            if steady is not None and steady.size == capture.size:
                second = vb.to_gray(steady.rgb, steady.size)
                # The target can change between captures before the click.
                # In that case prefer the latest frame, without claiming
                # unrelated background motion is proof of the click.
                if vb.button_region_changed(gray, second, match.center, (bw, bh)):
                    return ToolResult.failure("ui_unconfirmed", "Кнопка меняется без нажатия: "
                                              "невозможно безопасно проверить действие.")
                background_animated = vb.structural_window_change(gray, second)
                gray = second
        except (OSError, ValueError):
            pass
        screen.click(x, y)
        deadline = time.monotonic() + 4.0
        changed = False
        verified_by = ""
        while time.monotonic() < deadline:
            time.sleep(0.20)
            after, _ = screen.capture(hwnd)
            if after is None:
                # A foreground dialog may now cover the old window; treat that
                # as unconfirmed, unless an expected state can be verified.
                break
            current = vb.to_gray(after.rgb, after.size)
            if vb.button_region_changed(gray, current, match.center, (bw, bh), noise=baseline_noise):
                changed = True
                verified_by = "button_region_changed"
                break
            # Large changes elsewhere can verify a UI navigation, provided
            # they were NOT happening on their own before the click.
            if not background_animated and vb.structural_window_change(gray, current):
                changed = True
                verified_by = "structural_window_change"
                break
        if binding.expect_text:
            observation = self._visual_observation(root, binding.expect_text)
            if observation.state is not Tri.TRUE:
                return ToolResult.failure("ui_unconfirmed", f"Клик выполнен, но состояние «{binding.expect_text}» "
                                          "не подтверждено.", clicked=True)
        elif not changed:
            return ToolResult.failure("ui_unconfirmed", "Клик выполнен, но изменение окна не подтверждено.", clicked=True)
        return ToolResult.success("ui_element_invoked", element=element, method="visual_binding",
                                  window=str(_safe_attr(root, "Name", "")), verified=True,
                                  verification=verified_by or "expected_text",
                                  detail="Подтверждена реакция интерфейса, а не внешнее состояние соединения.")

    @_uia_thread
    def bind_button(self, label: str, window: str = "", expect_text: str = "", delay: float = 5.0) -> ToolResult:
        """Remember the button under the mouse pointer for later ``click_bound`` calls."""
        from jarvisai.ui_automation import visual_buttons as vb
        try:
            root = self._window(window)
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))
        hwnd = int(_safe_attr(root, "NativeWindowHandle", 0) or 0)
        screen = self._platform()
        time.sleep(max(0.0, min(float(delay), 15.0)))
        capture, reason = screen.capture(hwnd)
        info = screen.window_info(hwnd)
        if capture is None or info is None:
            return ToolResult.failure("ui_unconfirmed", self._ocr_issue(reason))
        cursor = screen.cursor()
        left, top, right, bottom = capture.bounds
        if not (left <= cursor[0] < right and top <= cursor[1] < bottom):
            return ToolResult.failure("invalid_args", "Курсор не над окном приложения: наведи его на кнопку.")
        # UIA sometimes reports a large parent pane instead of the small icon.
        # Such a rectangle makes a poor template: the actual button becomes
        # only a few pixels after resampling. Prefer a small cursor-centred
        # region unless UIA returned a genuine, reasonably sized control.
        cx, cy = cursor[0] - left, cursor[1] - top
        width, height = capture.size
        half = max(14, int(min(width, height) * 0.035))
        rect = (cx - half, cy - half, cx + half, cy + half)
        element_rect = screen.element_rect_at(cursor)
        if element_rect is not None:
            ex0, ey0, ex1, ey1 = element_rect
            ew, eh = ex1 - ex0, ey1 - ey0
            if (8 <= ew <= 0.18 * width and 8 <= eh <= 0.20 * height
                    and ex0 <= cursor[0] <= ex1 and ey0 <= cursor[1] <= ey1
                    and abs(cursor[0] - (ex0 + ex1) / 2) <= 0.40 * ew
                    and abs(cursor[1] - (ey0 + ey1) / 2) <= 0.40 * eh):
                rect = (ex0 - left, ey0 - top, ex1 - left, ey1 - top)

        # Hover can recolour or enlarge a button. Capturing its hovered
        # appearance creates a signature that disappears as soon as the user
        # moves the mouse back to JarvisAI. Save the NORMAL, unhovered image.
        # Use an opposite corner within the same window, never a click.
        inset = max(8, min(width, height) // 20)
        quiet_points = [(left + inset, top + inset),
                        (right - inset - 1, top + inset),
                        (left + inset, bottom - inset - 1),
                        (right - inset - 1, bottom - inset - 1)]
        quiet = max(quiet_points, key=lambda pt: (pt[0] - cursor[0]) ** 2 + (pt[1] - cursor[1]) ** 2)
        # Keeping a hover-altered image would silently create a broken binding.
        move = getattr(screen, "move_cursor", None)
        if not callable(move):
            return ToolResult.failure("not_supported", "Невозможно временно убрать курсор с кнопки.")
        try:
            move(*quiet)
            time.sleep(0.30)  # give CSS/Qt hover animations time to settle
            neutral, neutral_reason = screen.capture(hwnd)
        finally:
            move(*cursor)
        if neutral is None:
            return ToolResult.failure("ui_unconfirmed", self._ocr_issue(neutral_reason))
        if neutral.size != capture.size or neutral.bounds != capture.bounds:
            return ToolResult.failure("ui_unconfirmed", "Окно изменило размер во время привязки: повтори её.")
        gray = vb.to_gray(neutral.rgb, neutral.size)
        try:
            binding = vb.make_binding(label, info["app_key"], info["window_class"], gray, rect, expect_text)
            # Check the stored signature against the very image used to build
            # it. Reject blank panes and ambiguous lookalikes before saving.
            match = vb.locate(gray, binding)
            if match.status != "found":
                explanation = ("В выбранной области нет узнаваемой кнопки: наведи курсор на сам значок."
                               if match.status == "not_found" else
                               "Похожая кнопка найдена в нескольких местах; привязка небезопасна.")
                return ToolResult.failure("ambiguous" if match.status == "ambiguous" else "not_found", explanation)
            self._binding_store().add(binding)
        except ValueError as exc:
            return ToolResult.failure("invalid_args", str(exc))
        return ToolResult.success("ui_button_bound", element=label, application=info["app_key"])


    @_uia_thread
    def focus(self, element: str, window: str = "") -> ToolResult:
        try:
            control = self._find(self._window(window), element, exact=True)
            focus = getattr(control, "SetFocus", None)
            if not callable(focus) or not _safe_attr(control, "IsKeyboardFocusable", False):
                return ToolResult.failure("not_supported", "element cannot receive keyboard focus")
            focus()
            if not _observed(lambda: bool(_safe_attr(control, "HasKeyboardFocus", False)), 0.7):
                return ToolResult.failure("ui_unconfirmed", element, element=element)
            return ToolResult.success("ui_focused", element=element)
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))

    @_uia_thread
    def scroll(self, element: str, direction: str, window: str = "") -> ToolResult:
        try:
            control = self._find(self._window(window), element, exact=True)
            pattern = _safe_attr(control, "GetScrollPattern", None)
            scroll = getattr(pattern, "Scroll", None)
            axis = "Vertical" if direction in {"up", "down"} else "Horizontal"
            if not callable(scroll):
                return ToolResult.failure("not_supported", "named control is not scrollable")
            percent = axis + "ScrollPercent"
            before = _safe_attr(pattern, percent, -1)
            increasing = direction in {"down", "right"}
            if not isinstance(before, (float, int)) or before < 0:
                return ToolResult.failure("not_supported", "named control is not scrollable on this axis")
            if before == (100 if increasing else 0):
                return ToolResult.success("ui_scroll_boundary", element=element)
            # UIA ScrollAmount: SmallDecrement=1, NoAmount=2, SmallIncrement=4.
            amount = 4 if increasing else 1
            horizontal, vertical = (amount, 2) if axis == "Horizontal" else (2, amount)
            scroll(horizontal, vertical)

            def moved() -> bool:
                after = _safe_attr(pattern, percent, -1)
                return (0 <= after <= 100 and (after > before if increasing else after < before))

            if not _observed(moved, 0.7):
                return ToolResult.failure("ui_unconfirmed", element, element=element)
            return ToolResult.success("ui_scrolled", element=element, direction=direction)
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))

    def _actionable_parent(self, control: Any, element: str) -> Any:
        """Prefer a clickable parent when the spoken label belongs to a nested Text node."""
        wanted = _element_candidates(element)
        current = control
        for _ in range(5):
            parent_getter = getattr(current, "GetParentControl", None)
            parent = parent_getter() if callable(parent_getter) else None
            if parent is None:
                break
            ptype = self._control_type(parent)
            pname = _normal(_safe_attr(parent, "Name", ""))
            pid = _normal(_safe_attr(parent, "AutomationId", ""))
            if ptype in _ACTIONABLE_CONTROL_TYPES and (not pname and not pid or pname in wanted or pid in wanted):
                return parent
            current = parent
        return control

    @_uia_thread
    def connect_happ(self, hwnd: int, pid: int, profile: str) -> ToolResult:
        from jarvisai.ui_automation.integrations import connect_happ
        return connect_happ(self, hwnd, pid, profile)

    @_uia_thread
    def wait_for_browser_url(self, url: str, foreground: Callable[[], tuple[int, int] | None],
                             timeout: float) -> ToolResult:
        from jarvisai.ui_automation.integrations import wait_for_browser_url
        return wait_for_browser_url(self, url, foreground, timeout)

    @_uia_thread
    def search_youtube(self, query: str, url: str, foreground: Callable[[], tuple[int, int] | None],
                       send_keys: Callable[[list[str]], bool], send_text: Callable[[str], bool]) -> ToolResult:
        from jarvisai.ui_automation.integrations import search_youtube
        return search_youtube(self, query, url, foreground, send_keys, send_text)

    @_uia_thread
    def play_youtube(self, query: str, foreground: Callable[[], tuple[int, int] | None],
                     open_watch: Callable[[str], ToolResult], episode=None) -> ToolResult:
        from jarvisai.ui_automation.integrations import play_youtube
        return play_youtube(self, query, foreground, open_watch, episode=episode)

    @_uia_thread
    def active_browser_page(self, foreground) -> ToolResult:
        from jarvisai.ui_automation.browser_page import observe_page
        from jarvisai.ui_automation.integrations import _same_tab
        window = foreground()
        page = observe_page(self, _same_tab(self, window, foreground)) if window else None
        if page is None:
            return ToolResult.failure("browser_page_unconfirmed")
        return ToolResult.success("browser_page_observed", url=page.url)

    @_uia_thread
    def enter_browser_search(self, **kwargs) -> ToolResult:
        from jarvisai.ui_automation.browser_page import enter_search
        return enter_search(self, **kwargs)

    @_uia_thread
    def control_browser_media(self, **kwargs) -> ToolResult:
        from jarvisai.ui_automation.browser_page import control_media
        return control_media(self, **kwargs)

    @_uia_thread
    def run_site_task(self, **kwargs) -> ToolResult:
        from jarvisai.ui_automation.site_task import run_site_task
        return run_site_task(self, **kwargs)

    @_uia_thread
    def browser_destination(self, url: str, browser: str = "") -> ToolResult:
        from jarvisai.ui_automation.integrations import wait_for_browser_url
        return wait_for_browser_url(self, url, lambda: self._foreground_browser(browser), 2.0)

    def _foreground_browser(self, browser: str = "") -> tuple[int, int] | None:
        from jarvisai.winctl.manager import default_window_manager
        from jarvisai.tools.desktop_media import _BROWSER_EXE

        manager = self._window_manager or default_window_manager()
        ids = (browser,) if browser else tuple(_BROWSER_EXE)
        processes = {process for key in ids for process in _BROWSER_EXE.get(key, ())}
        for win in manager.list_windows():
            if win.foreground and win.process.casefold() in processes:
                return win.hwnd, win.pid
        return None

    @_uia_thread
    def browser_search_results(self) -> ToolResult:
        from jarvisai.ui_automation.integrations import visible_search_results
        return visible_search_results(self, self._foreground_browser)

    @_uia_thread
    def youtube_active_url(self) -> ToolResult:
        """Read the active YouTube URL from the *foreground browser address bar*.

        A browser title or a web page's own text is insufficient proof of
        which video is selected. This is read-only; no keyboard navigation or
        mouse actions are performed by this check.
        """
        try:
            import win32gui
            import win32process
            from jarvisai.ui_automation.integrations import _active_address_url, _youtube_parts

            foreground = win32gui.GetForegroundWindow()
            hwnd = win32gui.GetAncestor(foreground, 2) if foreground else 0
            if not hwnd:
                return ToolResult.failure("ui_unconfirmed", "Активное окно не найдено.")
            _thread, pid = win32process.GetWindowThreadProcessId(hwnd)
            root = self._api().ControlFromHandle(hwnd)
            if root is None or int(_safe_attr(root, "ProcessId", 0) or 0) != pid:
                return ToolResult.failure("ui_unconfirmed", "Не удалось подтвердить окно браузера.")
            url = _active_address_url(self, root)
            path, _params = _youtube_parts(url)
            if path not in {"/watch", "/results"}:
                return ToolResult.failure("ui_unconfirmed", "Адресная строка не подтверждает страницу YouTube.")
            if win32gui.GetAncestor(win32gui.GetForegroundWindow(), 2) != hwnd:
                return ToolResult.failure("focus_denied", "Во время проверки изменилось активное окно.")
            return ToolResult.success("youtube_url_confirmed", url=url, hwnd=hwnd, pid=pid,
                                      source="browser_address_bar")
        except (OSError, LookupError, RuntimeError, ValueError, ImportError) as exc:
            return ToolResult.failure("ui_unconfirmed", f"Не удалось прочитать адрес YouTube: {type(exc).__name__}")

    @_uia_thread
    def invoke(self, element: str, window: str = "", control_type: str = "") -> ToolResult:
        try:
            root = self._window(window)
            control = self._find(root, element, control_type, exact=True)
            if not control_type:
                control = self._actionable_parent(control, element)
            return self._invoke_control(root, control, element)
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))
        except Exception as exc:
            return ToolResult.failure("ui_automation_error", f"{type(exc).__name__}: {exc}")

    def _invoke_control(self, root: Any, control: Any, element: str) -> ToolResult:
        if not bool(_safe_attr(control, "IsEnabled", True)):
            return ToolResult.failure("disabled", element)

        errors: list[str] = []
        if bool(_safe_attr(control, "IsOffscreen", False)):
            scroll_getter = getattr(control, "GetScrollItemPattern", None)
            scroll_pattern = scroll_getter() if callable(scroll_getter) else None
            bring = getattr(scroll_pattern, "ScrollIntoView", None) if scroll_pattern is not None else None
            if callable(bring):
                try:
                    bring()
                except Exception as exc:
                    errors.append(f"scroll: {type(exc).__name__}")

        # Prefer semantic accessibility actions; different toolkits expose different patterns.
        for getter_name, method_name, success_method in (
            ("GetInvokePattern", "Invoke", "invoke"),
            ("GetSelectionItemPattern", "Select", "select"),
            ("GetLegacyIAccessiblePattern", "DoDefaultAction", "default_action"),
        ):
            getter = getattr(control, getter_name, None)
            pattern = getter() if callable(getter) else None
            action = getattr(pattern, method_name, None) if pattern is not None else None
            if callable(action):
                try:
                    action()
                    return ToolResult.success("ui_element_invoked", element=element,
                                              window=str(_safe_attr(root, "Name", "")), method=success_method)
                except Exception:
                    return ToolResult.failure("ui_unconfirmed", element, element=element)

        # A physical click is only safe in a visible, foreground window.
        click = getattr(control, "Click", None)
        if callable(click) and not _safe_attr(control, "IsOffscreen", True):
            hwnd = _safe_attr(root, "NativeWindowHandle", 0)
            foreground = self._api().GetForegroundControl()
            if not hwnd or _safe_attr(foreground, "NativeWindowHandle", 0) != hwnd:
                return ToolResult.failure("focus_denied", element)
            try:
                click()
                return ToolResult.success("ui_element_invoked", element=element,
                                          window=str(_safe_attr(root, "Name", "")), method="click")
            except Exception as exc:
                errors.append(f"click: {type(exc).__name__}")

        if errors:
            return ToolResult.failure("not_supported", f"не удалось активировать элемент {element}: " + "; ".join(errors[:3]))
        return ToolResult.failure("not_supported", f"элемент нельзя активировать: {element}")

    @_uia_thread
    def set_value(self, element: str, text: str, window: str = "") -> ToolResult:
        try:
            root = self._window(window)
            control = self._find(root, element, "edit", exact=True)
            if not bool(_safe_attr(control, "IsEnabled", True)):
                return ToolResult.failure("disabled", element)
            if _safe_attr(control, "IsPassword", False):
                return ToolResult.failure("denied", "protected input field")
            getter = getattr(control, "GetValuePattern", None)
            pattern = getter() if callable(getter) else None
            setter = getattr(pattern, "SetValue", None) if pattern is not None else None
            if not callable(setter):
                return ToolResult.failure("not_supported", f"поле не поддерживает безопасную установку значения: {element}")
            setter(str(text))
            if not _observed(lambda: _safe_attr(pattern, "Value", None) == text, 0.7):
                return ToolResult.failure("ui_unconfirmed", element, element=element)
            return ToolResult.success("ui_value_set", element=element, characters=len(str(text)),
                                      window=str(_safe_attr(root, "Name", "")))
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))
        except Exception as exc:
            return ToolResult.failure("ui_automation_error", f"{type(exc).__name__}: {exc}")

    @_uia_thread
    def select(self, element: str, value: str, window: str = "") -> ToolResult:
        try:
            root = self._window(window)
            control = self._find(root, element, exact=True)
            # Search nested items as well: many native lists/comboboxes wrap options in panes.
            matches = [child for child in self._walk(control)
                       if child is not control and _normal(_safe_attr(child, "Name", "")) == _normal(value)]
            if not matches:
                return ToolResult.failure("not_found", f"вариант {value} не найден в {element}")
            if len(matches) > 1:
                return ToolResult.failure("ambiguous", f"вариант {value} неоднозначен в {element}")
            item = matches[0]
            getter = getattr(item, "GetSelectionItemPattern", None)
            pattern = getter() if callable(getter) else None
            select = getattr(pattern, "Select", None) if pattern is not None else None
            if not callable(select):
                return ToolResult.failure("not_supported", "элемент списка нельзя выбрать")
            if not _safe_attr(item, "IsEnabled", True):
                return ToolResult.failure("disabled", value)
            if not _safe_attr(pattern, "IsSelected", False):
                select()
                if not _observed(lambda: bool(_safe_attr(pattern, "IsSelected", False)), 0.7):
                    return ToolResult.failure("ui_unconfirmed", value, element=value)
            return ToolResult.success("ui_item_selected", element=element, selection=value,
                                      window=str(_safe_attr(root, "Name", "")))
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))
        except Exception as exc:
            return ToolResult.failure("ui_automation_error", f"{type(exc).__name__}: {exc}")

    @_uia_thread
    def toggle(self, element: str, state: str = "toggle", window: str = "") -> ToolResult:
        try:
            root = self._window(window)
            control = self._find(root, element, "checkbox", exact=True)
            getter = getattr(control, "GetTogglePattern", None)
            pattern = getter() if callable(getter) else None
            toggle = getattr(pattern, "Toggle", None) if pattern is not None else None
            if not callable(toggle):
                return ToolResult.failure("not_supported", f"переключатель не поддерживается: {element}")
            previous = _state(pattern, "ToggleState")
            if previous not in (0, 1, 2):
                return ToolResult.failure("not_supported", "toggle state unavailable")
            desired = {"on": 1, "off": 0}.get(state)
            if previous == desired:
                return ToolResult.success("ui_toggle_already_set", element=element, state=state)
            # Three-state controls may need two toggles to reach a concrete requested state.
            for _ in range(2):
                toggle()
                if not _observed(lambda: _state(pattern, "ToggleState") != previous, 0.7):
                    break
                actual = _state(pattern, "ToggleState")
                if actual in (0, 1, 2) and (desired is None or actual == desired):
                    return ToolResult.success("ui_toggled", element=element, state=actual)
                previous = actual
            return ToolResult.failure("ui_unconfirmed", element, element=element)
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))
        except Exception as exc:
            return ToolResult.failure("ui_automation_error", f"{type(exc).__name__}: {exc}")

    @_uia_thread
    def expand(self, element: str, expanded: bool = True, window: str = "") -> ToolResult:
        """Раскрыть или свернуть меню/список через ExpandCollapsePattern."""
        try:
            root = self._window(window)
            control = self._find(root, element, exact=True)
            getter = getattr(control, "GetExpandCollapsePattern", None)
            pattern = getter() if callable(getter) else None
            if pattern is None:
                return ToolResult.failure("not_supported", f"элемент нельзя раскрыть: {element}")
            state = getattr(pattern, "ExpandCollapseState", None)
            state_value = getattr(state, "value", state)
            # UIA: 0 collapsed, 1 expanded, 2 partially expanded, 3 leaf node.
            if expanded and state_value in (1, 2):
                return ToolResult.success("ui_already_expanded", element=element, expanded=True)
            if not expanded and state_value in (0, 3):
                return ToolResult.success("ui_already_collapsed", element=element, expanded=False)
            method = getattr(pattern, "Expand" if expanded else "Collapse", None)
            if not callable(method):
                return ToolResult.failure("not_supported", f"операция недоступна: {element}")
            method()
            target_states = (1, 2) if expanded else (0,)
            if not _observed(lambda: _state(pattern, "ExpandCollapseState") in target_states, 0.7):
                return ToolResult.failure("ui_unconfirmed", element, element=element)
            return ToolResult.success("ui_expanded" if expanded else "ui_collapsed", element=element,
                                      expanded=bool(expanded), window=str(_safe_attr(root, "Name", "")))
        except LookupError as exc:
            return ToolResult.failure("not_found", str(exc))
        except Exception as exc:
            return ToolResult.failure("ui_automation_error", f"{type(exc).__name__}: {exc}")


class _WinScreen:
    """Thin Windows layer (capture, cursor, click, window info). Replaced by fakes in tests."""

    def capture(self, hwnd: int):
        from jarvisai.vision.visible_text import capture_window
        return capture_window(hwnd)

    def window_info(self, hwnd: int) -> dict | None:
        if sys.platform != "win32" or not hwnd:
            return None
        try:
            import psutil
            import win32gui
            import win32process
            _tid, pid = win32process.GetWindowThreadProcessId(hwnd)
            return {"app_key": psutil.Process(pid).name().casefold(),
                    "window_class": win32gui.GetClassName(hwnd)}
        except Exception:  # noqa: BLE001 - any failure means "unknown window"
            return None

    def cursor(self) -> tuple[int, int]:
        import win32api
        return win32api.GetCursorPos()

    def element_rect_at(self, point: tuple[int, int]):
        try:
            import uiautomation as auto
            control = auto.ControlFromPoint(point[0], point[1])
            rect = control.BoundingRectangle
            return (rect.left, rect.top, rect.right, rect.bottom) if control is not None else None
        except Exception:  # noqa: BLE001
            return None

    def move_cursor(self, x: int, y: int) -> None:
        import win32api
        win32api.SetCursorPos((x, y))

    def point_belongs_to(self, hwnd: int, x: int, y: int) -> bool:
        import win32gui
        top = win32gui.WindowFromPoint((x, y))
        return bool(top) and win32gui.GetAncestor(top, 2) == win32gui.GetAncestor(hwnd, 2)

    def click(self, x: int, y: int) -> None:
        import win32api
        import win32con
        original = win32api.GetCursorPos()
        try:
            win32api.SetCursorPos((x, y))
            time.sleep(0.05)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        finally:
            # Do not mistake a persistent mouse-hover highlight for proof
            # that a click changed the application's state.
            win32api.SetCursorPos(original)
            time.sleep(0.08)
