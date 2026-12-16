"""Actions on the visible document of a confirmed browser tab."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable
from urllib.parse import parse_qsl, urlsplit

from jarvisai.core.types import ToolResult
from jarvisai.ui_automation.integrations import (
    _active, _aria_roles, _available, _invoke, _label, _link_urls, _page, _same_tab, _value, _wait,
)
from jarvisai.ui_automation.windows import _safe_attr
from jarvisai.web_address import browser_url, same_site

_WINDOW = Callable[[], tuple[int, int] | None]
_SEARCH_NAMES = frozenset({
    "search", "searchbox", "search input", "search query", "search term", "searchbar", "search videos", "find",
    "поиск", "найти", "введите запрос", "поисковый запрос", "строка поиска", "введите название", "поиск видео",
    "поиск по названию", "фильмы, сериалы, персоны", "фильмы, сериалы, жанры и персоны",
    "фильмы, сериалы, мультфильмы", "rechercher", "suchen", "buscar", "cerca",
})
_SEARCH_LABEL = re.compile(r"^(?:search|поиск|найти|buscar|rechercher|suchen)(?:\s*[:…]|\s+(?:in|on|for|в|на|по)\b)", re.I)
_SEARCH_TRIGGERS = _SEARCH_NAMES | {"open search", "открыть поиск"}
_SHORTCUT_LABEL = re.compile(r"\s*\((?:[a-zа-я]|esc|space|пробел|ctrl\+[^)]+)\)$", re.I)

_MEDIA_NAMES = {
    "play": {"play", "play video", "play audio", "play track", "resume", "resume playback",
             "воспроизвести", "воспроизвести видео", "воспроизвести музыку", "воспроизвести трек", "продолжить воспроизведение"},
    "pause": {"pause", "pause video", "pause audio", "pause track", "pause playback",
              "пауза", "пауза видео", "приостановить", "приостановить видео", "приостановить воспроизведение"},
    "next": {"next video", "next track", "next song", "next episode", "skip to next track", "skip to next",
             "следующее видео", "следующий ролик", "следующий трек", "следующая песня", "следующий эпизод"},
    "previous": {"previous video", "previous track", "previous song", "previous episode", "skip to previous",
                 "предыдущее видео", "предыдущий ролик", "предыдущий трек", "предыдущая песня", "предыдущий эпизод"},
    "stop": {"stop playback", "stop video", "stop audio", "остановить воспроизведение", "остановить видео"},
    "mute": {"mute", "mute video", "mute player", "отключить звук", "выключить звук", "отключить звук видео"},
    "unmute": {"unmute", "unmute video", "unmute player", "включить звук", "включить звук видео"},
    "fullscreen": {"fullscreen", "full screen", "enter fullscreen", "полноэкранный режим", "во весь экран"},
    "exit_fullscreen": {"exit fullscreen", "exit full screen", "выйти из полноэкранного режима", "свернуть полноэкранный режим"},
}
_OPPOSITE = {
    "play": "pause", "pause": "play", "mute": "unmute", "unmute": "mute",
    "fullscreen": "exit_fullscreen", "exit_fullscreen": "fullscreen",
}
_CURRENT_MEDIA_IDS = {"now-playing", "nowplaying", "current-track", "current-media", "player-title", "playing-title"}


@dataclass(frozen=True)
class Page:
    document: Any
    url: str


def observe_page(ui, foreground: _WINDOW, accepts: Callable[[str], bool] | None = None) -> Page | None:
    committed = ""

    def match(value: str) -> bool:
        nonlocal committed
        url = browser_url(value)
        if url and (accepts is None or accepts(url)):
            committed = url
            return True
        return False

    document = _page(ui, foreground, match)
    return Page(document, committed) if document is not None else None


def _items(ui, page, *, frames: bool = False):
    return [element for element in ui._walk(page, skip_descendants=lambda node:
            not frames and node is not page and ui._control_type(node) == "document") if _active(element)]


def _field_names(element) -> set[str]:
    ident = str(_safe_attr(element, "AutomationId", "") or "").casefold()
    help_text = str(_safe_attr(element, "HelpText", "") or "").casefold()
    return {_label(element), ident, help_text, ident.replace("-", " ").replace("_", " ")}


def search_fields(ui, document) -> list:
    matches = []
    for element in _items(ui, document):
        kind = ui._control_type(element)
        if kind not in {"edit", "combobox"} or _safe_attr(element, "IsPassword", False):
            continue
        if _safe_attr(_safe_attr(element, "GetValuePattern", None), "IsReadOnly", False):
            continue
        names = _field_names(element)
        if (names & _SEARCH_NAMES or "searchbox" in _aria_roles(element)
                or any(_SEARCH_LABEL.match(name) for name in names)):
            matches.append(element)
    # Some UIA trees expose one input as both combobox and its child Edit.
    edits = [element for element in matches if ui._control_type(element) == "edit"]
    boxes = [element for element in matches if ui._control_type(element) == "combobox"
             and all(_safe_attr(edit, "GetParentControl", None) != element for edit in edits)]
    return edits + boxes


def _pick_field(fields: list):
    if len(fields) == 1:
        return fields[0]
    focused = [field for field in fields if _safe_attr(field, "HasKeyboardFocus", False)]
    return focused[0] if len(focused) == 1 else None


def enter_search(ui, *, foreground: _WINDOW, query: str, submit: bool, expected_url: str,
                 send_keys, send_text) -> ToolResult:
    accepts = (lambda url: same_site(expected_url, url)) if expected_url else None
    if expected_url:
        if _wait(lambda: _available(lambda: observe_page(ui, foreground, accepts)), 7.0) is None:
            return ToolResult.failure("browser_page_unconfirmed")
    window = foreground()
    if window is None:
        return ToolResult.failure("browser_context_changed")
    current = _same_tab(ui, window, foreground)
    page = _wait(lambda: _available(lambda: observe_page(ui, current, accepts)), 4.0)
    if page is None:
        return ToolResult.failure("browser_context_changed" if current() is None else "browser_page_unconfirmed")
    initial_url = page.url

    def same_origin():
        return observe_page(ui, current, lambda url: same_site(initial_url, url))

    fields = search_fields(ui, page.document)
    if not fields:
        triggers = [element for element in _items(ui, page.document)
                    if ui._control_type(element) in {"button", "hyperlink"} and _label(element) in _SEARCH_TRIGGERS
                    and all(browser_url(link) and same_site(initial_url, browser_url(link))
                            for link in _link_urls(element, base_url=initial_url))]
        if len(triggers) == 1 and current() and same_origin() is not None and _available(
                lambda: _invoke(triggers[0]), True):
            def revealed():
                updated = same_origin()
                return search_fields(ui, updated.document) or None if updated is not None else None
            fields = _wait(lambda: _available(revealed), 3.0) or []
    field = _pick_field(fields)
    if field is None:
        code = "browser_search_ambiguous" if fields else "browser_search_field_missing"
        return ToolResult.failure("browser_context_changed" if current() is None else code)

    def ready():
        return bool(current() and _active(field) and _safe_attr(field, "HasKeyboardFocus", False))

    focus = getattr(field, "SetFocus", None)
    if not ready() and callable(focus) and current() and same_origin() is not None:
        focus()
    if not (_wait(lambda: ready() or None, 0.8) and same_origin() is not None
            and ready() and send_keys(["ctrl", "a"]) and ready() and send_text(query)):
        return ToolResult.failure("browser_context_changed" if current() is None else "browser_search_input_failed")
    if _wait(lambda: (ready() and _value(field) == query) or None, 1.0) is None:
        return ToolResult.failure("browser_context_changed" if current() is None else "browser_search_input_unconfirmed")
    if not submit:
        return ToolResult.success("browser_search_text_entered", submitted=False)
    before_submit = same_origin()
    if not before_submit or not ready() or _value(field) != query or not send_keys(["enter"]):
        return ToolResult.failure("browser_context_changed" if current() is None else "browser_search_submit_failed")

    def results():
        observed = same_origin()
        if not observed or observed.url == before_submit.url:
            return None
        try:
            return any(value == query for _, value in parse_qsl(
                urlsplit(observed.url).query, max_num_fields=100)) or None
        except ValueError:
            return None

    verified = _wait(lambda: _available(results), 2.0) is True
    return ToolResult.success("browser_page_search_submitted", submitted=True, results_verified=verified)


def _media_label(element) -> str:
    return _SHORTCUT_LABEL.sub("", _label(element)).rstrip("….")


def _player_parent(ui, control) -> bool:
    for _ in range(5):
        control = _safe_attr(control, "GetParentControl", None)
        if control is None or ui._control_type(control) == "document":
            return False
        label = _label(control)
        if re.search(r"\b(?:player|плеер|видеоплеер|аудиоплеер)\b", label):
            return True
        if _aria_roles(control) & {"audio", "video"}:
            return True
    return False


def _media_buttons(ui, controls, action):
    generic = {"next": {"next", "далее", "следующий"}, "previous": {"previous", "назад", "предыдущий"},
               "stop": {"stop", "остановить"}}.get(action, ())
    return [node for node in controls
            if ui._control_type(node) == "button" and (
                _media_label(node) in _MEDIA_NAMES[action]
                or _media_label(node) in generic and _player_parent(ui, node))]


def _playing_title(controls):
    for node in controls:
        ident = str(_safe_attr(node, "AutomationId", "") or "").casefold()
        if ident in _CURRENT_MEDIA_IDS:
            name = _label(node)
            if name:
                return name
    return ""


def control_media(ui, *, foreground: _WINDOW, action: str, expected_url: str = "") -> ToolResult:
    if action not in _MEDIA_NAMES:
        return ToolResult.failure("invalid_args")
    window = foreground()
    if window is None:
        return ToolResult.failure("browser_context_changed")
    current = _same_tab(ui, window, foreground)
    accepts = (lambda url: same_site(expected_url, url)) if expected_url else None
    page = observe_page(ui, current, accepts)
    if page is None:
        return ToolResult.failure("browser_page_unconfirmed")
    controls = _items(ui, page.document, frames=True)
    controls_for_action = _media_buttons(ui, controls, action)
    opposite = _OPPOSITE.get(action)
    other_controls = _media_buttons(ui, controls, opposite) if opposite else []
    if len(controls_for_action) > 1 or (controls_for_action and other_controls) or len(other_controls) > 1:
        return ToolResult.failure("browser_player_ambiguous")
    if not controls_for_action:
        if other_controls:
            return ToolResult.success("browser_media_already", action=action, verified=True, already=True)
        return ToolResult.failure("browser_media_control_missing")
    target = controls_for_action[0]
    before = _playing_title(controls) if action in {"next", "previous"} else ""
    if (observe_page(ui, current, lambda url: url == page.url) is None or not current()
            or not _active(target) or target not in _media_buttons(ui, [target], action)):
        return ToolResult.failure("browser_context_changed")
    if not _invoke(target):
        return ToolResult.failure("browser_media_control_missing")

    def changed():
        latest = observe_page(ui, current, lambda url: same_site(page.url, url))
        if latest is None:
            return None
        if action in {"next", "previous"} and latest.url != page.url:
            return "navigation"
        current_controls = _items(ui, latest.document, frames=True)
        if opposite and latest.url == page.url and len(_media_buttons(ui, current_controls, opposite)) == 1:
            if not _media_buttons(ui, current_controls, action):
                return "state"
        if before and (title := _playing_title(current_controls)) and title != before:
            return "track"
        return None

    proof = _wait(lambda: _available(changed), 1.7) if opposite or action in {"next", "previous"} else None
    return ToolResult.success("browser_media_command_sent", action=action, verified=proof in {"state", "track"},
                              page_verified=proof == "navigation")
