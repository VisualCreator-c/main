"""App-specific UIA operations. All controls stay in the caller's COM context."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterable
from urllib.parse import parse_qs, unquote, urljoin, urlparse, urlsplit

from jarvisai.core.types import ToolResult
from jarvisai.ui_automation.windows import _safe_attr

if TYPE_CHECKING:
    from jarvisai.ui_automation.windows import WindowsUIAutomation


_CONNECT = frozenset({"connect", "connect vpn", "подключить", "подключиться", "подключить vpn"})
_DISCONNECT = frozenset({"disconnect", "disconnect vpn", "отключить", "отключиться", "отключить vpn"})
_PLAY = frozenset({"play", "play video", "воспроизвести", "воспроизвести видео"})
_PAUSE = frozenset({"pause", "pause video", "пауза", "приостановить", "приостановить видео"})
_SHORTCUT = re.compile(r"\s*\((?:k|к)\)$", re.I)
_FLAG = re.compile(r"[\U0001F1E6-\U0001F1FF]{2}")


def _label(control: Any) -> str:
    return " ".join(str(_safe_attr(control, "Name")).casefold().split())


def _profile_key(text: str) -> str:
    folded = " ".join(text.casefold().split())
    normalized = " ".join(_FLAG.sub(" ", folded).split()) or folded
    # Equivalent name of one known location; still require a unique exact UIA
    # match. Never fuzzy-click among similarly named VPN profiles.
    return {"йоханнесбург": "johannesburg", "иоганнесбург": "johannesburg"}.get(normalized, normalized)


def _active(control: Any) -> bool:
    return bool(_safe_attr(control, "IsEnabled", False)) and not _safe_attr(control, "IsOffscreen", True)


def _invoke(control: Any) -> bool:
    for getter, method in (("GetInvokePattern", "Invoke"), ("GetLegacyIAccessiblePattern", "DoDefaultAction")):
        action = getattr(_safe_attr(control, getter, None), method, None)
        if callable(action):
            action()
            return True
    return False


def _wait(probe: Callable[[], Any], seconds: float) -> Any:
    # Probe immediately, then back off gently. This keeps fast UI transitions
    # responsive without hammering slow COM trees or shortening the timeout for
    # genuinely slow apps/network pages.
    deadline = time.monotonic() + seconds
    interval = 0.08
    while True:
        value = probe()
        remaining = deadline - time.monotonic()
        if value is not None or remaining <= 0:
            return value
        time.sleep(min(remaining, interval))
        interval = min(0.25, interval * 1.5)


def _window(ui: WindowsUIAutomation, hwnd: int, pid: int) -> Any | None:
    # A window can disappear and its handle can be reassigned while we wait.
    if not hwnd or not pid:
        return None
    try:
        root = ui._api().ControlFromHandle(hwnd)
    except (OSError, LookupError):
        return None
    if _safe_attr(root, "ProcessId", 0) == pid and _safe_attr(root, "NativeWindowHandle", 0) == hwnd:
        return root
    return None


def _buttons(ui: WindowsUIAutomation, controls: Iterable[Any], names: frozenset[str]) -> list[Any]:
    return [control for control in controls if ui._control_type(control) == "button"
            and _active(control) and _SHORTCUT.sub("", _label(control)) in names]


@dataclass(frozen=True)
class _HappView:
    rows: tuple[Any, ...]
    connect: Any | None
    disconnect: Any | None

    @property
    def selected(self) -> bool:
        return len(self.rows) == 1 and _safe_attr(self.rows[0], "IsSelected", False) is True


def connect_happ(ui: WindowsUIAutomation, hwnd: int, pid: int, profile: str) -> ToolResult:
    wanted = _profile_key(profile)

    def view() -> _HappView:
        root = _window(ui, hwnd, pid)
        controls = list(ui._walk(root)) if root is not None else []
        rows = []
        for control in controls:
            if not _active(control):
                continue
            label = _profile_key(_label(control))
            if label != wanted:
                # Some lists expose the server label on a child Text control.
                if label or ui._control_type(control) not in {"listitem", "treeitem", "dataitem", "radiobutton"}:
                    continue
                if not any(ui._control_type(child) == "text" and _profile_key(_label(child)) == wanted
                           for child in ui._children(control)):
                    continue
            pattern = _safe_attr(control, "GetSelectionItemPattern", None)
            if callable(getattr(pattern, "Select", None)):
                rows.append(pattern)
        connect = _buttons(ui, controls, _CONNECT)
        disconnect = _buttons(ui, controls, _DISCONNECT)
        return _HappView(tuple(rows), connect[0] if len(connect) == 1 and not disconnect else None,
                         disconnect[0] if len(disconnect) == 1 and not connect else None)

    def ready() -> _HappView | None:
        state = view()
        return state if state.rows and (state.connect is not None or state.disconnect is not None) else None

    state = _wait(ready, 2.0)
    if state is None:
        latest = view()
        if (latest.connect is not None or latest.disconnect is not None) and not latest.rows:
            return ToolResult.failure("happ_profile_unavailable", profile, profile=profile)
        return ToolResult.failure("happ_controls_unavailable", "Happ connection controls unavailable")
    if len(state.rows) > 1:
        return ToolResult.failure("happ_profile_ambiguous", profile, profile=profile)
    if state.disconnect is not None:
        if state.selected:
            return ToolResult.success("happ_connected", profile=profile, already=True)
        if _safe_attr(state.rows[0], "IsSelected", None) is not False:
            return ToolResult.failure("happ_controls_unavailable", "Cannot read Happ selection")
        if not _invoke(state.disconnect):
            return ToolResult.failure("happ_controls_unavailable", "Cannot disconnect current Happ profile")
        def disconnected() -> _HappView | None:
            current = view()
            return current if current.connect is not None and len(current.rows) == 1 else None

        state = _wait(disconnected, 3.0)
        if state is None:
            return ToolResult.failure("happ_connection_unconfirmed", profile, profile=profile)

    if not state.selected:
        state.rows[0].Select()

    def selected() -> _HappView | None:
        state = view()
        return state if state.selected and state.connect is not None else None

    state = _wait(selected, 2.0)
    if state is None or not _invoke(state.connect):
        return ToolResult.failure("happ_controls_unavailable", "Cannot select and connect Happ profile")

    def connected() -> bool | None:
        state = view()
        return True if state.selected and state.disconnect is not None else None

    if _wait(connected, 7.0):
        return ToolResult.success("happ_connected", profile=profile, already=False)
    return ToolResult.failure("happ_connection_unconfirmed", profile, profile=profile)


def _youtube_parts(url: str) -> tuple[str, dict[str, list[str]]]:
    try:
        url = url.strip()
        if url in {"youtube.com", "www.youtube.com"} or url.startswith(("youtube.com/", "www.youtube.com/")):
            url = "https://" + url
        parts = urlparse(url)
        if parts.scheme == "https" and parts.netloc.lower() in {"www.youtube.com", "youtube.com"}:
            return parts.path or "/", parse_qs(parts.query, max_num_fields=32)
    except ValueError:
        pass
    return "", {}


def _video_id(url: str) -> str | None:
    path, params = _youtube_parts(url)
    keys = params.get("v", ())
    if path == "/watch" and len(keys) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{11}", keys[0]):
        return keys[0]
    return None


def _value(control: Any) -> str:
    for getter in ("GetValuePattern", "GetLegacyIAccessiblePattern"):
        value = _safe_attr(_safe_attr(control, getter, None), "Value")
        if isinstance(value, str) and value:
            return value
    return ""


_ADDRESS_NAMES = ("address bar", "address and search", "search or enter address",
                  "адресная строка", "адрес и поисков", "адресная и поисковая",
                  "строка поиска и адреса", "умная строка", "omnibox")


def _address_control(control: Any) -> bool:
    identity = " ".join((str(_safe_attr(control, "Name", "")),
                         str(_safe_attr(control, "AutomationId", "")))).casefold()
    return any(name in identity for name in _ADDRESS_NAMES)


def _active_address_url(ui: WindowsUIAutomation, root: Any) -> str:
    """Read a browser's visible address bar when Document.Value is empty.

    Chromium-based browsers (including Yandex) frequently expose the URL in
    the omnibox Edit control instead of in the page Document.  Only trust a
    named, visible address-bar edit: arbitrary text fields may contain URLs.
    """
    for control in ui._walk(root, skip_descendants=lambda item: ui._control_type(item) == "document"):
        if (ui._control_type(control) != "edit" or _safe_attr(control, "IsOffscreen", True)
                or not _address_control(control)):
            continue
        value = _value(control).strip()
        if value.startswith("youtube.com/") or value.startswith("www.youtube.com/"):
            value = "https://" + value
        if _youtube_parts(value)[0]:
            return value
    return ""


def _link_urls(control: Any, *, base_url: str = "") -> tuple[str, ...]:
    legacy = _safe_attr(control, "GetLegacyIAccessiblePattern", None)
    exposed = (_value(control), _safe_attr(control, "HelpText", ""), _safe_attr(legacy, "Description", ""))
    urls = []
    for value in exposed:
        if not isinstance(value, str):
            continue
        value = value.strip()
        if base_url and value.startswith("/"):
            try:
                value = urljoin(base_url, value)
            except ValueError:
                continue
        elif not base_url and value.startswith(("/watch?", "/@", "/channel/", "/playlist?", "/shorts/")):
            value = "https://www.youtube.com" + value
        if value.startswith(("https://", "http://", "youtube.com/", "www.youtube.com/")):
            urls.append(value)
    return tuple(urls)


def _ui_property(control: Any, name: str, property_id: int) -> Any:
    value = _safe_attr(control, name, None)
    if value is not None:
        return value
    element = _safe_attr(control, "Element", None)
    getter = getattr(element, "GetCurrentPropertyValue", None)
    if callable(getter):
        try:
            return getter(property_id)
        except (OSError, ValueError, RuntimeError):
            return None
    return None


def _aria_roles(control: Any) -> set[str]:
    return set(str(_ui_property(control, "AriaRole", 30101) or "").casefold().split())


def _video_heading(ui: WindowsUIAutomation, control: Any) -> bool:
    return (ui._control_type(control) == "heading"
            or str(_safe_attr(control, "LocalizedControlType", "")).casefold() in {"heading", "заголовок"}
            or _ui_property(control, "HeadingLevel", 30173) in range(80051, 80060)
            or "heading" in _aria_roles(control))


def _video_title(ui: WindowsUIAutomation, control: Any, in_heading: bool) -> bool:
    element_id = str(_safe_attr(control, "AutomationId", "") or "").casefold()
    if element_id in {"video-title", "video-title-link"}:
        return True
    label = _label(control)
    # Some Chromium versions flatten the heading but retain the time and
    # view count in the link's accessible name.
    metadata = re.search(r"\b(?:views?|просмотр\w*)\b", label) and re.search(
        r"\b(?:\d+:\d{2}|\d+\s+(?:seconds?|minutes?|hours?|секунд\w*|минут\w*|час\w*))\b", label)
    return bool(label and (in_heading or _video_heading(ui, control) or metadata))


def _click_visible(control: Any, foreground: Callable[[], tuple[int, int] | None]) -> bool:
    click = getattr(control, "Click", None)
    if callable(click) and _active(control) and foreground():
        click()
        return True
    return False


def _page(
    ui: WindowsUIAutomation, foreground: Callable[[], tuple[int, int] | None],
    matches: Callable[[str], bool],
) -> Any | None:
    window = foreground()
    if window is None:
        return None
    root = _window(ui, *window)
    if root is None:
        return None
    documents_without_url = []
    document_has_other_url = False
    address = ""
    # One bounded traversal instead of a full Document pass followed by a
    # second full Address-bar pass (slow on YouTube's large UIA tree).
    for control in ui._walk(root, skip_descendants=lambda item: ui._control_type(item) == "document"):
        ctype = ui._control_type(control)
        if ctype in {"document", "edit"} and _safe_attr(control, "IsOffscreen", True):
            continue
        if ctype == "document":
            value = _value(control).strip()
            if matches(value):
                return control if foreground() == window else None
            if re.match(r"(?i)^(?:https?://|about:|(?:chrome|edge|browser)://|[^/\s]+\.[^/\s]+/)", value):
                document_has_other_url = True
            else:
                documents_without_url.append(control)
        elif (ctype == "edit" and not address and _address_control(control)
              and not _safe_attr(control, "HasKeyboardFocus", False)):
            # An edit that still owns focus may hold an unsubmitted URL.
            address = _value(control).strip()
    # A committed document URL takes precedence over a provisional address.
    if not document_has_other_url and documents_without_url and matches(address):
        return documents_without_url[0] if foreground() == window else None
    return None


def wait_for_browser_url(
    ui: WindowsUIAutomation, url: str, foreground: Callable[[], tuple[int, int] | None], timeout: float,
) -> ToolResult:
    from jarvisai.web_address import browser_url, same_site

    normalized = browser_url(url, allow_bare=False)
    if not normalized:
        return ToolResult.failure("invalid_args")
    target = urlsplit(normalized)
    try:
        query = parse_qs(target.query, keep_blank_values=True, max_num_fields=100)
    except ValueError:
        return ToolResult.failure("invalid_args")

    def matches(value: str) -> bool:
        value = value.strip()
        if value and "://" not in value:
            value = f"{target.scheme}://{value}"
        observed = browser_url(value, allow_bare=False)
        if not observed or not same_site(normalized, observed):
            return False
        try:
            current = urlsplit(observed)
            if unquote(current.path or "/") != unquote(target.path or "/"):
                return False
            found = parse_qs(current.query, keep_blank_values=True, max_num_fields=100)
            return all(found.get(key) == values for key, values in query.items()) and (
                not target.fragment or current.fragment == target.fragment
            )
        except ValueError:
            return False

    if _wait(lambda: _page(ui, foreground, matches), timeout) is None:
        return ToolResult.failure("browser_navigation_unconfirmed",
                                  "Браузер не подтвердил загрузку страницы по запрошенному адресу.")
    return ToolResult.success("browser_navigation_verified", url=url, verified=True)


def visible_search_results(ui: WindowsUIAutomation, foreground: Callable[[], tuple[int, int] | None]) -> ToolResult:
    """Read visible result headings from the currently committed search page."""
    from jarvisai.tools.web_results import RESULT_LIMIT, public_destination

    def provider(value: str) -> str:
        try:
            parts = urlsplit(value if "://" in value else "https://" + value)
            host = (parts.hostname or "").removeprefix("www.")
            query = parse_qs(parts.query, max_num_fields=100)
        except ValueError:
            return ""
        if host in {"google.com", "google.ru", "google.co.uk", "bing.com"} and parts.path == "/search" and query.get("q"):
            return host
        if host in {"yandex.ru", "ya.ru", "yandex.com"} and parts.path.rstrip("/") == "/search" and query.get("text"):
            return host
        if host in {"duckduckgo.com", "html.duckduckgo.com"} and query.get("q"):
            return host
        return ""

    window = foreground()
    if window is None:
        return ToolResult.failure("web_results_unavailable")
    hosts: set[str] = set()

    def search_page(value: str) -> bool:
        if host := provider(value):
            hosts.add(host)
            return True
        return False

    current = _same_tab(ui, window, foreground)
    root = _page(ui, current, search_page)
    if root is None:
        return ToolResult.failure("web_results_unavailable")

    items = []
    seen = set()
    for control in ui._walk(root, skip_descendants=lambda node: node is not root
                            and ui._control_type(node) in {"document", "navigation"}):
        if ui._control_type(control) != "hyperlink" or not _active(control):
            continue
        parent = _safe_attr(control, "GetParentControl", None)
        heading = any(_video_heading(ui, item) for item in ui._children(control))
        if not heading and not (parent is not None and _video_heading(ui, parent)):
            continue
        title = " ".join(str(_safe_attr(control, "Name", "")).split())[:160]
        for link in _link_urls(control):
            if not public_destination(link):
                continue
            host = (urlsplit(link).hostname or "").removeprefix("www.")
            if title and host not in hosts and link not in seen:
                items.append({"title": title, "host": host, "url": link})
                seen.add(link)
                break
        if len(items) >= RESULT_LIMIT:
            break
    if current() != window or not items:
        return ToolResult.failure("web_results_unavailable")
    return ToolResult.success("web_active_results", entries=items)


_YOUTUBE_SEARCH_LABELS = frozenset({
    "search", "search youtube", "search query", "поиск", "поиск на youtube", "найти",
    "введите запрос", "введите поисковый запрос", "поисковый запрос",
})


def _tab_id(ui: WindowsUIAutomation, window: tuple[int, int]) -> tuple[int, ...]:
    root = _window(ui, *window)
    if root is None:
        return ()
    for control in ui._walk(root, skip_descendants=lambda item: ui._control_type(item) == "document"):
        if ui._control_type(control) != "tabitem":
            continue
        pattern = _safe_attr(control, "GetSelectionItemPattern", None)
        if not _safe_attr(pattern, "IsSelected", False):
            continue
        runtime_id = _safe_attr(control, "GetRuntimeId", ()) or _safe_attr(
            _safe_attr(control, "Element", None), "GetRuntimeId", ())
        if runtime_id:
            return tuple(runtime_id)
    return ()


def _same_tab(
    ui: WindowsUIAutomation, window: tuple[int, int], foreground: Callable[[], tuple[int, int] | None],
) -> Callable[[], tuple[int, int] | None]:
    tab = _tab_id(ui, window)

    def current() -> tuple[int, int] | None:
        if foreground() != window or (tab and _tab_id(ui, window) != tab):
            return None
        return window

    return current


def search_youtube(
    ui: WindowsUIAutomation, query: str, url: str, foreground: Callable[[], tuple[int, int] | None],
    send_keys: Callable[[list[str]], bool], send_text: Callable[[str], bool],
) -> ToolResult:
    window = foreground()
    if window is None:
        return ToolResult.failure("focus_denied", "Выбранное окно браузера потеряло фокус.")
    current = _same_tab(ui, window, foreground)

    def form():
        page = _page(ui, current, lambda value: bool(_youtube_parts(value)[0]))
        if page is None:
            return None
        controls = [item for item in ui._walk(page, skip_descendants=lambda node:
                    node is not page and ui._control_type(node) == "document")
                    if _active(item)]
        inputs = [item for item in controls if ui._control_type(item) in {"edit", "combobox"}
                  and not _safe_attr(item, "IsPassword", False)
                  and (_label(item) in _YOUTUBE_SEARCH_LABELS
                       or str(_safe_attr(item, "AutomationId", "")).casefold() == "search")]
        edits = [item for item in inputs if ui._control_type(item) == "edit"]
        fields = edits or inputs
        if len(fields) != 1:
            return None
        buttons = _buttons(ui, controls, _YOUTUBE_SEARCH_LABELS)
        return fields[0], buttons[0] if len(buttons) == 1 else None

    focus_lost = ToolResult.failure("focus_denied", "Во время поиска сменилась вкладка браузера.")
    found = _wait(form, 6.0)
    if current() is None:
        return focus_lost
    if found is None:
        return ToolResult.failure("browser_navigation_unconfirmed",
                                  "В исходной вкладке не найдено поле поиска YouTube.")
    edit, _ = found

    def focused():
        return True if current() and _safe_attr(edit, "HasKeyboardFocus", False) else None

    focus = getattr(edit, "SetFocus", None)
    if not focused() and callable(focus):
        focus()
    if not _wait(focused, 0.6):
        _click_visible(edit, current)
        _wait(focused, 0.5)
    if focused() and send_keys(["ctrl", "a"]) and focused():
        send_text(query)

    def typed():
        return True if current() and _value(edit) == query else None

    if not _wait(typed, 0.7):
        # Some providers accept a UIA value even when Unicode input is ignored.
        for getter in ("GetValuePattern", "GetLegacyIAccessiblePattern"):
            pattern = _safe_attr(edit, getter, None)
            setter = getattr(pattern, "SetValue", None)
            if callable(setter) and current() and not _safe_attr(pattern, "IsReadOnly", False):
                setter(query)
                if _wait(typed, 0.7):
                    break
    if current() is None:
        return focus_lost
    if not typed():
        return ToolResult.failure("browser_navigation_unconfirmed",
                                  "Поле поиска YouTube не приняло запрос в исходной вкладке.")

    if focused() and send_keys(["enter"]):
        verified = wait_for_browser_url(ui, url, current, 2.5)
        if verified.ok:
            return verified
    # If Enter was ignored, only operate the named search button next to a
    # confirmed search field holding this exact query in the original tab.
    if current() is None:
        return focus_lost
    found = form()
    if found is not None and current():
        field, submit = found
        if submit is not None and _value(field) == query and not _invoke(submit):
            _click_visible(submit, current)
    verified = wait_for_browser_url(ui, url, current, 8.0)
    return verified if current() else focus_lost


def _available(call: Callable[[], Any], on_stale: Any = None) -> Any:
    """UIA_E_ELEMENTNOTAVAILABLE means the provider replaced the element."""
    try:
        return call()
    except Exception as exc:
        code = getattr(exc, "hresult", getattr(exc, "winerror", None))
        if code is None and exc.args:
            code = exc.args[0]
        if isinstance(code, int) and code & 0xffffffff == 0x80040201:
            return on_stale
        raise


def play_youtube(
    ui: WindowsUIAutomation, query: str, foreground: Callable[[], tuple[int, int] | None],
    open_watch: Callable[[str], ToolResult],
    *, episode=None,
) -> ToolResult:
    from jarvisai.agent.task_phrases import matches_episode
    search_seen = False

    def is_search(url: str) -> bool:
        path, params = _youtube_parts(url)
        return path == "/results" and params.get("search_query") == [query]

    def first_video() -> tuple[str | None, Any, tuple[int, int], tuple[str, ...], str] | None:
        nonlocal search_seen
        window = foreground()
        if window is None:
            return None
        page = _page(ui, lambda: window if foreground() == window else None, is_search)
        if page is None:
            return None
        search_seen = True

        def page_controls(root):
            return ui._walk(root, skip_descendants=lambda item: item is not root and
                            ui._control_type(item) in {"document", "navigation"})

        controls = list(page_controls(page))
        main = next((item for item in controls
                     if _safe_attr(item, "LandmarkType", 0) == 80002
                     or "main" in _aria_roles(item)), None)
        if main is not None:
            controls = list(page_controls(main))
        title_labels = set()
        ordered: list[str] = []
        first_link = None
        for control in controls:
            kind = ui._control_type(control)
            if kind != "hyperlink":
                if _video_heading(ui, control):
                    title_labels.add(_label(control))
                continue

            if episode is not None and not matches_episode(_label(control), episode):
                continue
            urls = _link_urls(control)
            video = next((video_id for url in urls if (video_id := _video_id(url))), None)
            if video is not None and video not in ordered:
                if first_link is None:
                    first_link = control
                ordered.append(video)
                if len(ordered) >= 20:
                    break
            elif not urls and first_link is None and _active(control):
                in_heading = bool(_label(control)) and _label(control) in title_labels
                parent = _safe_attr(control, "GetParentControl", None)
                in_heading = in_heading or (parent is not None and _video_heading(ui, parent))
                if _video_title(ui, control, in_heading) and foreground() == window:
                    return None, control, window, (), _label(control)
        if foreground() != window or first_link is None:
            return None
        urls = tuple(f"https://www.youtube.com/watch?v={item}" for item in ordered)
        return ordered[0], first_link, window, urls, _label(first_link)

    found = _wait(lambda: _available(first_video), 10.0)
    if found is None:
        if episode is not None and search_seen:
            return ToolResult.failure("episode_not_verified")
        detail = ("В выдаче YouTube браузер не показал доступный заголовок или ссылку ролика."
                  if search_seen else "В выбранной вкладке не подтверждена выдача YouTube по нужному запросу.")
        return ToolResult.failure("media_result_unavailable", detail, search_verified=search_seen)
    video, link, window, result_urls, title = found
    active_window = _wait(lambda: _available(lambda: _same_tab(ui, window, foreground)), 0.7)
    if active_window is None:
        return ToolResult.failure("focus_denied", "Не удалось подтвердить вкладку с выдачей.")
    if _available(lambda: _page(ui, active_window, is_search)) is None:
        return ToolResult.failure("media_open_unconfirmed", "Вкладка с выдачей YouTube сменилась.")

    if _available(active_window) is None:
        return ToolResult.failure("focus_denied", "Вкладка с выдачей YouTube сменилась.")
    # A stale response may arrive after the action took effect. Verify first.
    invoked = _active(link) and _available(lambda: _invoke(link), True)
    clicked = not invoked and _available(lambda: _click_visible(link, active_window), True)
    watch_window = active_window

    def read_watch_id() -> str | None:
        candidate = None

        def recognize(value: str) -> bool:
            nonlocal candidate
            candidate = _video_id(value)
            return candidate is not None and (video is None or candidate == video)

        page = _page(ui, watch_window, recognize)
        return candidate if page is not None else None

    confirmed = _wait(lambda: _available(read_watch_id), 4.0) if invoked or clicked else None
    if not confirmed and _available(lambda: _page(ui, active_window, is_search)) is not None:
        # A provider can accept Invoke without navigating. Re-resolve the
        # same first result before trying an actual click.
        refreshed = _wait(lambda: _available(first_video), 1.0)
        if refreshed is not None and refreshed[0] == video and refreshed[2] == window and (
                video is not None or (title and _label(refreshed[1]) == title)):
            if _available(lambda: _click_visible(refreshed[1], active_window), True):
                confirmed = _wait(lambda: _available(read_watch_id), 4.0)

    if not confirmed and video is not None and _available(lambda: _page(ui, active_window, is_search)) is not None:
        opened = open_watch(f"https://www.youtube.com/watch?v={video}")
        if not opened.ok:
            return opened
        watch_window = foreground
        confirmed = _wait(lambda: _available(read_watch_id), 4.0)

    if confirmed is None:
        return ToolResult.failure("media_open_unconfirmed", "Браузер не подтвердил открытие первого ролика YouTube.")
    if video is None:
        video = confirmed
        result_urls = (f"https://www.youtube.com/watch?v={video}",)

    url = f"https://www.youtube.com/watch?v={video}"

    def is_watch(value: str) -> bool:
        return _video_id(value) == video

    def watch_page() -> Any | None:
        return _available(lambda: _page(ui, watch_window, is_watch))

    def player() -> tuple[Any, bool] | None:
        page = watch_page()
        if page is None:
            return None
        controls = list(ui._walk(page))
        play = _buttons(ui, controls, _PLAY)
        pause = _buttons(ui, controls, _PAUSE)
        if len(pause) == 1 and not play:
            return pause[0], True
        if len(play) == 1 and not pause:
            return play[0], False
        return None

    def started() -> bool | None:
        current = _available(player)
        return True if current is not None and current[1] else None

    state = _wait(lambda: _available(player), 4.5)
    if state is not None:
        control, playing = state
        if not playing and watch_page() is not None and _available(lambda: _invoke(control), True):
            playing = bool(_wait(started, 2.5))
        if not playing:
            fresh = _available(player)
            if fresh and fresh[1]:
                playing = True
            elif fresh and _available(lambda: _click_visible(fresh[0], watch_window), True):
                playing = bool(_wait(started, 2.5))
        if playing:
            return ToolResult.success("media_playing", query=query, url=url,
                                      verified=True, queue_urls=result_urls, video_id=video,
                                      window=window, video_title=title)
    if watch_page() is not None:
        return ToolResult.failure("media_play_unconfirmed", "YouTube playback unconfirmed", url=url,
                                  queue_urls=result_urls, video_id=video, window=window,
                                  page_verified=True, playback_verified=False)
    return ToolResult.failure("media_open_unconfirmed", "YouTube watch page unconfirmed", url=url)
