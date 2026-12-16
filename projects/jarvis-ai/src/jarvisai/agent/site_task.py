"""Recognize explicit search → website → catalog requests without splitting titles."""
from __future__ import annotations

import re

from jarvisai.agent.nlu.interaction import browser_id
from jarvisai.agent.nlu.slots import site_url
from jarvisai.agent.task_phrases import ordinal
from jarvisai.core.types import Intent

_ENGINES = {
    "яндекс": "yandex", "яндексе": "yandex", "yandex": "yandex",
    "google": "google", "гугл": "google", "гугле": "google",
    "bing": "bing", "duckduckgo": "duckduckgo",
}
_ENGINE_NAMES = "|".join(map(re.escape, _ENGINES))
_FIND_SITE = re.compile(
    r"(?:(?:зайди|открой|перейди)\s+(?:в\s+|на\s+)?(?P<start>[^,.;]+?)(?:\s*[,.;]+\s*|\s+))?"
    r"(?:найди|поищи)\s+(?:там\s+)?(?:в\s+(?P<engine>\w+)\s+)?"
    r"(?:сайт|сервис)\s+(?P<site>.+?)"
    rf"(?:\s+в\s+(?P<engine_after>{_ENGINE_NAMES}))?"
    r"(?:\s+(?:и|м)\s+(?:перейди\s+(?:в\s+него|на\s+него|туда)|открой\s+(?:его|сайт)))?$",
    re.I,
)
_RESULT_RU = re.compile(
    r"(?:\s*[,.;]\s*(?:и\s+|затем\s+)?|\s+(?:и\s+|затем\s+)?)"
    r"(?:открой|зайди\s+на|перейди\s+на|выбери|нажми\s+на)\s+"
    r"(?P<position>[\w-]+)\s+(?:сайт|результат|ссылку)(?:\s+в\s+выдаче)?$", re.I,
)
_OPEN_SITE = re.compile(r"(?:открой|зайди\s+на|перейди\s+на)\s+(?:сайт\s+)?(?P<site>.+?)$", re.I)
_FIND_BY_ENGINE = re.compile(
    r"(?:найди|поищи|отыщи|отыскать)\s+(?:в|через)\s+(?P<engine>\w+)\s+"
    r"(?:сайт\s+|сервис\s+)?(?P<site>.+?)"
    r"(?:\s*(?:,|;|\s+(?:и|потом|затем))\s*(?:открой\s+(?:его|сайт)|"
    r"(?:перейди|зайди)\s+(?:на\s+него|в\s+него|туда)))?$", re.I,
)
_SITE_SEARCH = re.compile(
    r"(?:\s*[,.;]\s*(?:(?:и|затем|потом)\s+)?|\s+(?:и(?:\s+потом)?|затем|потом)\s+)"
    r"(?:"
    r"(?:найди|поищи|отыщи|введи)\s+(?:на\s+(?:сайте\s+)?(?P<after>\S+)|"
    r"там(?!\s+(?:сайт|сервис)\s)|на\s+н[её]м)"
    r"|(?:на\s+(?:сайте\s+)?(?P<before>\S+)|там|на\s+н[её]м)\s+"
    r"(?:в\s+(?:поле\s+)?поиск[ае]?\s+)?(?:найди|поищи|отыщи|введи|набери)"
    r")\s*:?\s+(?P<query>.+)$", re.I,
)
_SEARCH = re.compile(
    r"(?:[.;,]\s*|\s+и\s+|\s+затем\s+|\s+(?=на\s+))"
    r"(?:(?:на\s+(?P<site>(?:(?![.,;!?]\s).)+?)\s+|там\s+)?"
    r"(?:в\s+поиске\s+введи|введи\s+в\s+поиск|найди|поищи))"
    r'(?:\s+там)?\s*:?\s+(?P<query>["«“][^"»”]+["»”]|[^.;!?\n]+?)'
    r"\s*(?:[,;]\s*|\s+)(?:и\s+|затем\s+)?"
    r"(?P<action>включи|запусти|воспроизведи|открой)\s+"
    r"(?:это\s+|найденн(?:ое|ый)\s+)?(?:видео|фильм|ролик|результат)[.!?\s]*$",
    re.I,
)
_EN = re.compile(
    r"(?:in\s+(?P<browser>[^,]+),\s*)?(?:use\s+)?(?P<engine>yandex|google|bing|duckduckgo)"
    r"\s+to\s+find\s+(?:the\s+)?(?:site\s+)?(?P<site>.+?),\s*"
    r"(?:open\s+(?:it|(?:the\s+)?(?P<position>[\w-]+)\s+(?:site|result)),\s*)?"
    r"(?:search\s+(?:there\s+)?for|find)\s+(?P<query>.+?)"
    r"(?:\s+(?:and\s+)?(?P<action>play|open)\s+(?:it|the\s+(?:video|movie|result)))?[.!?\s]*$",
    re.I,
)


def _clean(value: str) -> str:
    return value.strip().strip("\"«»“”'").strip()


def _search_only(source: str, default_engine: str) -> dict | None:
    match = _SITE_SEARCH.search(source)
    if not match:
        return None
    prefix = source[:match.start()]
    selected = _RESULT_RU.search(prefix)
    position = ordinal(selected["position"]) if selected else 0
    if selected and not position:
        return None
    opening_text = prefix[:selected.start()] if selected else prefix
    opening = _FIND_SITE.fullmatch(opening_text) or _FIND_BY_ENGINE.fullmatch(opening_text)
    direct = not opening and not position
    opening = opening or _OPEN_SITE.fullmatch(opening_text)
    if not opening:
        return None
    site = _clean(opening["site"])
    engine_name = opening.groupdict().get("engine") or opening.groupdict().get("engine_after")
    start = opening.groupdict().get("start", "") or ""
    engine = _ENGINES.get(engine_name.casefold()) if engine_name else _ENGINES.get(start.casefold(), default_engine)
    browser = browser_id(start) if start and start.casefold() not in _ENGINES else ""
    if start and not browser and start.casefold() not in _ENGINES:
        return None
    if direct and (re.search(r"\s+в\s+\S+$", site) or site_url(site) == site_url("YouTube")):
        # Direct YouTube and commands that name a browser have existing contextual routes.
        return None
    query = _clean(match["query"].strip(" .!?"))
    if not engine or not 0 < len(site) <= 160 or not 0 < len(query) <= 300:
        return None
    other = _clean(match["before"] or match["after"] or "")
    if other and other.casefold() not in {site.casefold(), "нём", "нем"}:
        if not site_url(site) or site_url(site) != site_url(other):
            return None
    if any(char in site for char in ",;\n") or any(ord(char) < 32 for char in site + query):
        return None
    return dict(site=site, query=query, engine=engine, browser=browser, position=position,
                play=False, direct=direct, search_only=True)


def looks_like_site_search(text: str) -> bool:
    """Detect a requested second browser step even if the site name is unclear."""
    match = _SITE_SEARCH.search(text)
    if not match:
        return False
    prefix = text[:match.start()]
    return bool(_FIND_BY_ENGINE.fullmatch(prefix) or _FIND_SITE.fullmatch(prefix) or _OPEN_SITE.fullmatch(prefix))


def parse_site_task(text: str, lang: str, default_engine: str) -> Intent | None:
    source = re.sub(r"^\s*(?:(?:джарвис|jarvis|пожалуйста|можешь|можете)[,\s]+)+", "", text, flags=re.I).strip()
    browser = ""
    position = 0
    direct = False
    search_only = False
    if lang == "en":
        match = _EN.fullmatch(source)
        if not match:
            return None
        site, query = match["site"], match["query"]
        engine = match["engine"].casefold()
        if match["position"]:
            position = ordinal(match["position"])
            if position < 1:
                return None
        if match["browser"]:
            browser = browser_id(match["browser"])
            if not browser:
                return None
        action = match["action"]
        play = bool(action and action.casefold() == "play")
        search_only = action is None
    else:
        match = _SEARCH.search(source)
        if not match:
            slots = _search_only(source, default_engine)
            return Intent("browser.site_task", slots, 1.0, lang, text) if slots else None
        prefix = source[:match.start()]
        selected = _RESULT_RU.search(prefix)
        if selected:
            position = ordinal(selected["position"])
            if position < 1:
                return None
            prefix = prefix[:selected.start()]
        opening = _FIND_SITE.fullmatch(prefix) or _FIND_BY_ENGINE.fullmatch(prefix)
        if not opening:
            opening = _OPEN_SITE.fullmatch(prefix)
            direct = not position
        if not opening:
            return None
        site, query = opening["site"], match["query"]
        engine_name = opening.groupdict().get("engine") or opening.groupdict().get("engine_after")
        start = opening.groupdict().get("start")
        engine = default_engine
        if start:
            if start.casefold() in _ENGINES:
                engine = _ENGINES[start.casefold()]
            elif not (browser := browser_id(start)):
                return None
        if engine_name:
            if engine_name.casefold() not in _ENGINES:
                return None
            engine = _ENGINES[engine_name.casefold()]
        if match["site"]:
            requested_site = _clean(match["site"])
            known_site = site_url(_clean(site))
            if (requested_site.casefold() != _clean(site).casefold()
                    and (not known_site or site_url(requested_site) != known_site)):
                return None
        play = match["action"].casefold() != "открой"
    site, query = _clean(site), _clean(query)
    if (not 0 < len(site) <= 160 or not 0 < len(query) <= 300 or
            any(char in site for char in ",;\n") or any(ord(char) < 32 for char in site + query)):
        return None
    return Intent("browser.site_task", dict(site=site, query=query, engine=engine, browser=browser,
                                            play=play, position=position, direct=direct, search_only=search_only),
                  1.0, lang, text)
