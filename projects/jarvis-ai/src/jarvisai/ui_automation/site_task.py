"""Follow a named site and its own search controls in the user's browser."""
from __future__ import annotations

import re
from contextlib import suppress
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit

from jarvisai.agent.nlu.slots import site_url
from jarvisai.core.types import ToolResult
from jarvisai.tools.web_results import public_destination
from jarvisai.ui_automation.integrations import (
    _active, _aria_roles, _available, _buttons, _invoke, _label, _link_urls, _page,
    _PAUSE, _PLAY, _same_tab, _value, _video_heading, _wait,
)
from jarvisai.ui_automation.windows import _safe_attr

_SEARCH = frozenset({"search", "найти", "поиск", "открыть поиск"})
_SEARCH_FIELDS = _SEARCH | {
    "search videos", "поиск видео", "фильмы, сериалы, персоны", "фильмы, сериалы, жанры и персоны",
    "фильмы, сериалы, мультфильмы", "введите название", "введите запрос", "поиск по названию",
}
# Both exact domains are listed by the service. The Russian home page can
# redirect to the international domain depending on the browser's region.
_IVI_HOSTS = frozenset({"ivi.ru", "ivi.tv"})
_WATCH = _PLAY | {"смотреть", "смотреть фильм", "начать просмотр", "watch", "watch now", "play movie"}
_BLOCKED = frozenset({"купить", "оплатить", "войти для просмотра", "оформить подписку", "взять напрокат",
                      "subscribe to watch", "sign in to watch", "buy", "rent"})
_AD_LABELS = frozenset({"реклама", "пропустить рекламу", "advertisement", "skip ad"})
_NON_RESULT = re.compile(r"\b(?:трейлер\w*|тизер\w*|trailer|teaser)\b", re.I)


def _host(value: str) -> str:
    value = value if "://" in value else "https://" + value
    if not public_destination(value):
        return ""
    return (urlsplit(value).hostname or "").casefold().removeprefix("www.")


def _site_hosts(host: str) -> frozenset[str]:
    return _IVI_HOSTS if host in _IVI_HOSTS else frozenset({host})


def _name(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", value.casefold().replace("ё", "е")))


def _heading_name(label: str) -> str:
    return re.split(r"\s+[|—–-]\s+", label, maxsplit=1)[0].strip()


def _title_rank(label: str, query: str) -> int:
    base = _heading_name(label)
    if _name(base) == _name(query):
        return 2
    if not _NON_RESULT.search(label) and ":" in base and _name(base.split(":", 1)[0]) == _name(query):
        return 1
    return 0


def _controls(ui, page):
    return [item for item in ui._walk(page, skip_descendants=lambda node:
             node is not page and ui._control_type(node) == "document") if _active(item)]


def _activate(control, guard) -> bool:
    # Only use the accessibility action of the observed control.
    return bool(guard() and _active(control) and _available(lambda: _invoke(control), True))


@dataclass(frozen=True)
class SearchLink:
    control: Any
    title: str
    url: str


def _search_hosts(url: str) -> set[str]:
    host = _host(url)
    if host == "yandex.ru":
        return {"yandex.ru", "ya.ru", "yandex.com"}
    return {host}


def _heading_link(ui, control) -> bool:
    parent = _safe_attr(control, "GetParentControl", None)
    return (_video_heading(ui, control)
            or (parent is not None and _video_heading(ui, parent))
            or any(_video_heading(ui, child) for child in ui._children(control)))


def _site_links(ui, page, search_url):
    hosts = _search_hosts(search_url)
    headings = []
    other_links = []
    seen_headings = set()
    seen_other = set()
    main = next((item for item in _controls(ui, page) if "main" in _aria_roles(item)), page)
    for control in _controls(ui, main):
        if ui._control_type(control) != "hyperlink":
            continue
        title = _label(control)
        if not title or title in _AD_LABELS:
            continue
        parent = _safe_attr(control, "GetParentControl", None)
        if parent is not None and _label(parent) in _AD_LABELS:
            continue
        exposed = _link_urls(control, base_url=search_url)
        if any(_host(value) == "yabs.yandex.ru" for value in exposed):
            continue
        url = next((value for value in exposed if (host := _host(value)) and host not in hosts), "")
        heading = _heading_link(ui, control)
        if not url and exposed and not heading and not any(
                _host(value) in hosts and urlsplit(value).path.startswith("/clck/") for value in exposed):
            continue
        # Result title and image can expose the same link. For positional
        # navigation count each visible heading once, in its observed order.
        item = SearchLink(control, title, url)
        key = url or title
        if heading and key not in seen_headings:
            headings.append(item)
            seen_headings.add(key)
        elif not heading and (url or not exposed) and key not in seen_other:
            other_links.append(item)
            seen_other.add(key)
    return headings, other_links


def _matches_brand(title: str, names: set[str]) -> bool:
    title = _name(_heading_name(title))
    return any(title == name or title.startswith(name + prefix)
               for name in names for prefix in (" онлайн кинотеатр", " смотреть онлайн", " official"))


def _pick_site(ui, page, site, search_url, position):
    official = site_url(site) or ""
    expected_host = _host(official)
    expected_hosts = _site_hosts(expected_host)
    if not expected_host:
        official = ""
    names = {_name(site)}
    if expected_host:
        names.add(_name(expected_host.split(".", 1)[0]))
    headings, links = _site_links(ui, page, search_url)
    if position:
        # A navigation/sidebar link is not a numbered result. Flat trees
        # still work when a main results landmark or public URLs expose rows.
        rows = headings or [item for item in links if item.url or _matches_brand(item.title, names)]
        if position > len(rows):
            return None
        item = rows[position - 1]
        host = _host(item.url)
        if host:
            matches = host in expected_hosts if expected_host else (
                _matches_brand(item.title, names) or _name(host.split(".", 1)[0]) in names)
            if matches:
                return item.url, item.control, host
        elif _matches_brand(item.title, names):
            return (official, None, expected_host) if official else ("", item.control, "")
        return ToolResult.failure("site_task_order_mismatch", position=position)

    rows = headings + links
    if expected_host:
        for item in rows:
            if _host(item.url) in expected_hosts:
                return item.url, item.control, expected_host
        # Known destinations can be opened directly when the engine only
        # exposes a branded heading or wraps its link in a redirect.
        if any(not item.url and _matches_brand(item.title, names) for item in rows):
            return official, None, expected_host
    else:
        candidates = {}
        for item in rows:
            if (host := _host(item.url)) and (
                    _matches_brand(item.title, names) or _name(host.split(".", 1)[0]) in names):
                candidates.setdefault(host, item)
        if len(candidates) == 1:
            host, item = next(iter(candidates.items()))
            return item.url, item.control, host
        if candidates:
            return None
        matches = [item for item in rows if not item.url and _matches_brand(item.title, names)]
        if len(matches) == 1:
            return "", matches[0].control, ""
    return None


def _search_field(ui, page):
    fields = []
    for item in _controls(ui, page):
        if ui._control_type(item) not in {"edit", "combobox"} or _safe_attr(item, "IsPassword", False):
            continue
        names = {_label(item), str(_safe_attr(item, "AutomationId", "")).casefold(),
                 str(_safe_attr(item, "HelpText", "")).casefold()}
        if names & _SEARCH_FIELDS or "searchbox" in (names | _aria_roles(item)):
            fields.append(item)
    edits = [item for item in fields if ui._control_type(item) == "edit"]
    return (edits or fields)[0] if len(edits or fields) == 1 else None


def _result(ui, page, query, page_url, *, unique=True):
    results = {}
    allowed_hosts = _site_hosts(_host(page_url))
    for control in _controls(ui, page):
        if ui._control_type(control) not in {"hyperlink", "button"}:
            continue
        rank = _title_rank(_label(control), query)
        if not rank or (_NON_RESULT.search(_label(control)) and not _NON_RESULT.search(query)):
            continue
        urls = _link_urls(control, base_url=page_url)
        same_site = [url for url in urls if _host(url) in allowed_hosts]
        if urls and not same_site:
            continue
        url = next(iter(same_site), "")
        results.setdefault(url or id(control), (rank, url, control))
    if not results:
        return None
    high = max(item[0] for item in results.values())
    matches = [item for item in results.values() if item[0] == high]
    return matches[0][1:] if len(matches) == 1 or not unique else None


def _same_route(value: str, destination: str) -> bool:
    """Check the destination path and query before adopting a replacement tab."""
    with suppress(ValueError):
        actual = urlsplit(value if "://" in value else "https://" + value)
        expected = urlsplit(destination)
        if actual.path.rstrip("/") != expected.path.rstrip("/"):
            return False
        observed = parse_qs(actual.query, keep_blank_values=True, max_num_fields=100)
        return all(observed.get(key) == values for key, values in parse_qs(
            expected.query, keep_blank_values=True, max_num_fields=100).items())
    return False


def run_site_task(ui, *, search_url, site, query, play, foreground, navigate, send_keys, send_text,
                  position=0, direct_url="", search_only=False):
    def fail(code):
        if current is not None and current() is None:
            return ToolResult.failure("site_task_focus")
        return ToolResult.failure(code)

    current = None
    window = None
    page_url = ""

    def observe_page(matches, *, after_action=False, destination="", accepts=None):
        nonlocal current, window, page_url
        address = ""

        def observe(value):
            nonlocal address
            if not matches(value):
                return False
            address = value if "://" in value else "https://" + value
            return True

        bound = current if current is not None else foreground
        page = _page(ui, bound, observe)
        if page is not None and (accepts is None or accepts(page)):
            page_url = address
            return page

        if not after_action or current is None or current() is not None:
            return None
        candidate = foreground()
        if candidate is None or candidate[1] != window[1]:
            return None
        # Try a replacement tab only after Jarvis has requested navigation.
        # Pin its identity and verify the committed destination before typing or clicking.
        new_tab = _same_tab(ui, candidate, foreground)
        page = _page(ui, new_tab, lambda value: observe(value) and (
            not destination or _same_route(value, destination)))
        if page is None or (accepts is not None and not accepts(page)) or new_tab() != candidate:
            return None
        window, current, page_url = candidate, new_tab, address
        return page

    expected_host = _host(direct_url)
    site_name = _name(site)

    def identify_site(value):
        observed = _host(value)
        if expected_host:
            return observed in _site_hosts(expected_host)
        return bool(observed) and observed not in _search_hosts(search_url) and (
            _name(observed.split(".", 1)[0]) == site_name)

    def site_page(**kwargs):
        return observe_page(identify_site, **kwargs)

    if direct_url:
        def direct_page():
            return observe_page(lambda value: identify_site(value) and _same_route(value, direct_url))

        page = _wait(lambda: _available(direct_page), 9.0)
        if page is None or (window := foreground()) is None:
            return fail("site_task_open")
        current = _same_tab(ui, window, foreground)
        page = direct_page()
    else:
        def search_page():
            return observe_page(lambda value: _same_search(value, search_url))

        if _wait(lambda: _available(search_page), 9.0) is None or (window := foreground()) is None:
            return fail("site_task_engine")
        current = _same_tab(ui, window, foreground)

        def website_result():
            page = search_page()
            return _pick_site(ui, page, site, search_url, position) if page is not None else None

        choice = _wait(lambda: _available(website_result), 5.0)
        if isinstance(choice, ToolResult):
            return choice
        if choice is None:
            if position:
                return fail("site_task_order_unavailable")
            official = site_url(site) or ""
            if not _host(official) or search_page() is None:
                return fail("site_task_website")
            choice = official, None, _host(official)
        url, link, expected_host = choice

        if search_page() is None:
            return fail("site_task_engine")
        def landed():
            return _available(lambda: site_page(after_action=True, destination=url))

        page = None
        if link is not None and _activate(link, search_page):
            page = _wait(landed, 7.0)
        # Retry only while the original search page is still active. A new
        # unrelated tab must never receive the address or the search query.
        if page is None and url and search_page() is not None and navigate(url, current).ok:
            page = _wait(landed, 7.0)

    if page is None:
        return fail("site_task_open")
    expected_host = _host(page_url)

    def field(**kwargs):
        page = site_page(accepts=lambda item: _search_field(ui, item) is not None, **kwargs)
        return _search_field(ui, page) if page is not None else None

    edit = field()
    if edit is None:
        triggers = [item for item in _controls(ui, page)
                    if ui._control_type(item) in {"button", "hyperlink"} and _label(item) in _SEARCH]
        if len(triggers) != 1:
            return fail("site_task_field")
        trigger = triggers[0]
        urls = _link_urls(trigger, base_url=page_url)
        url = next((value for value in urls if _host(value) in _site_hosts(expected_host)), "")
        if urls and not url:
            return fail("site_task_field")
        if not _activate(trigger, site_page):
            if not url or site_page() is None or not navigate(url, current).ok:
                return fail("site_task_field")
        edit = _wait(lambda: _available(lambda: field(after_action=True, destination=url)), 5.0)
    if edit is None:
        return fail("site_task_field")

    def focused():
        return bool(current() and _active(edit) and _safe_attr(edit, "HasKeyboardFocus", False))

    focus = getattr(edit, "SetFocus", None)
    if not focused() and callable(focus) and site_page() is not None:
        focus()
    if not _wait(lambda: focused() or None, 0.7):
        return fail("site_task_field")
    if not (site_page() is not None and focused() and send_keys(["ctrl", "a"]) and focused()
            and send_text(query) and _wait(lambda: (focused() and _value(edit) == query) or None, 1.0)):
        return fail("site_task_field")

    def result():
        page = site_page()
        return _result(ui, page, query, page_url, unique=not search_only) if page is not None else None

    # Live-search catalogs already show results as the user types.
    match = _wait(lambda: _available(result), 1.0)
    if match is None:
        if focused() and site_page() is not None:
            send_keys(["enter"])
        match = _wait(lambda: _available(result), 7.0)
    if match is None:
        return fail("site_task_result")
    if search_only:
        return ToolResult.success("site_search_verified", site=_host(page_url), title=query, search_verified=True)
    url, control = match
    if url:
        if not navigate(url, current).ok:
            return fail("site_task_result")
    elif not _activate(control, site_page):
        return fail("site_task_result")

    def matches_title(page):
        if _title_rank(_label(page), query):
            return True
        heading = any(_video_heading(ui, item) and _title_rank(_label(item), query)
                      for item in _controls(ui, page))
        return heading and not _search_field(ui, page)

    def title_page(**kwargs):
        return site_page(accepts=matches_title, **kwargs)

    page = _wait(lambda: _available(lambda: title_page(after_action=True, destination=url)), 7.0)
    if page is None:
        return fail("site_task_title")
    if not play:
        return ToolResult.success("site_result_verified", site=_host(page_url), title=query, page_verified=True)

    def player(*, after_action=False):
        page = title_page(after_action=after_action)
        if page is None:
            return None
        controls = _controls(ui, page)
        if any(_label(item) in _AD_LABELS for item in controls):
            return None
        pause = _buttons(ui, controls, _PAUSE)
        start = _buttons(ui, controls, _WATCH)
        if len(pause) == 1 and not start:
            return True, None
        if len(start) == 1 and not pause:
            return False, start[0]
        if _buttons(ui, controls, _BLOCKED):
            return False, None
        return None

    state = _wait(lambda: _available(player), 5.0)
    if state and not state[0]:
        if state[1] is None:
            return fail("site_task_access")
        if _activate(state[1], title_page):
            def started():
                observed = _available(lambda: player(after_action=True))
                return observed if observed and (observed[0] or observed[1] is None) else None

            state = _wait(started, 6.0)
    if state and not state[0] and state[1] is None:
        return fail("site_task_access")
    if state and state[0]:
        return ToolResult.success("site_playback_verified", site=_host(page_url), title=query,
                                  page_verified=True, playback_verified=True)
    return fail("site_task_play")


def _same_search(value: str, url: str) -> bool:
    with suppress(ValueError):
        current = urlsplit(value if "://" in value else "https://" + value)
        target = urlsplit(url)
        host = _host(value)
        if host not in _search_hosts(url) or current.path.rstrip("/") != target.path.rstrip("/"):
            return False
        observed = parse_qs(current.query, max_num_fields=100)
        requested = parse_qs(target.query)
        return all([" ".join(value.casefold().split()) for value in observed.get(key, ())]
                   == [" ".join(value.casefold().split()) for value in values]
                   for key, values in requested.items())
    return False
