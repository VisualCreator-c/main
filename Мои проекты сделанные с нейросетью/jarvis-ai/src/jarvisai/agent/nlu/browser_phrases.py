"""Explicit requests to edit a webpage search field or control a browser player."""
from __future__ import annotations

import re

from jarvisai.agent.nlu.interaction import browser_id, parse_interaction
from jarvisai.core.types import Intent
from jarvisai.web_address import SEARCH_HOME

_SEARCH_SCOPE = (
    r"(?:в (?:поисковике|поле поиска|поиск(?:е)?)(?: (?:на сайте )?(?P<ru_site>[^«“\"]+?))?|"
    r"на сайте (?P<ru_host>[^«“\"]+?) в поиске|"
    r"in (?:the )?(?:search (?:box|field)|search engine)(?: (?:on )?(?P<en_site>[^«“\"]+?))?)"
)
_ENTER = re.compile(r"\s+(?:и\s+нажми\s+(?:enter|ввод|энтер)|and\s+press\s+enter)$", re.I)
_QUOTED = r'(?:"[^"]+"|«[^»]+»|“[^”]+”)'
_VERB = r"(?P<verb>введи|впиши|напечатай|набери|найди|поищи|type|enter|find|search(?: for)?)"
_SCOPE_FIRST = re.compile(r"^" + _SEARCH_SCOPE + r"\s+" + _VERB + r"\s*:?\s+(?P<query>.+)$", re.I)
_VERB_FIRST = re.compile(
    r"^" + _VERB + r"\s+" + _SEARCH_SCOPE + r"(?::\s*|\s+(?=" + _QUOTED + r"$))(?P<query>.+)$", re.I)
_GENERIC_AFTER = re.compile(
    r"^" + _VERB + r"\s+(?:в (?:поисковике|поле поиска|поиск(?:е)?)|into (?:the )?search (?:box|field))"
    r"\s+(?P<query>.+)$", re.I)
_ENGINE_NAMES = "|".join(re.escape(name) for name in sorted(SEARCH_HOME, key=len, reverse=True))
_ENGINE_FIRST = re.compile(
    r"^(?:в|in)\s+(" + _ENGINE_NAMES + r")\s+(?:найди|поищи|search(?: for)?|find)\s+(.+)$", re.I)
_TEXT_FIRST = re.compile(
    r"^" + _VERB + r"\s+(?P<query>" + _QUOTED + r"|.+?)\s+" + _SEARCH_SCOPE + r"$", re.I)
# Unqualified commands keep their existing Windows-media meaning. An explicit
# browser or website opts in to the page-specific transport.
_TARGET = re.compile(r"^(.+?)\s+(?:в|во|через|in|using)\s+(.+)$", re.I)
_SITE = re.compile(r"^(.+?)\s+(?:на сайте|на странице|on (?:the )?(?:site|page))\s+(.+)$", re.I)
_ACTIONS = {
    "воспроизведи видео": "play", "проиграй видео": "play", "воспроизведи музыку": "play",
    "выключи плеер": "pause", "поставь музыку на паузу": "pause", "пауза музыки": "pause",
    "включи следующий ролик": "next", "следующий эпизод": "next", "предыдущий эпизод": "previous",
    "включи следующее": "next", "включи предыдущее": "previous", "play next": "next", "play previous": "previous",
    "останови плеер": "stop", "полностью останови видео": "stop", "stop video": "stop",
    "выключи звук плеера": "mute", "заглуши плеер": "mute", "mute player": "mute", "mute video": "mute",
    "включи звук плеера": "unmute", "unmute player": "unmute", "unmute video": "unmute",
    "разверни видео на весь экран": "fullscreen", "полноэкранный режим видео": "fullscreen",
    "make video fullscreen": "fullscreen", "выйди из полноэкранного режима видео": "exit_fullscreen",
    "exit video fullscreen": "exit_fullscreen",
}
_SUBMIT_VERBS = frozenset({"найди", "поищи", "find", "search", "search for"})


def parse_page_command(text: str, lang: str) -> Intent | None:
    cleaned = re.sub(r"^\s*(?:(?:эй|hey)\s+)?(?:джарвис|jarvis)[,\s]+", "", text, flags=re.I).strip()
    body = cleaned
    submit = _ENTER.search(body.rstrip(" .!?"))
    if submit:
        body = body[:submit.start()]
    if engine := _ENGINE_FIRST.fullmatch(body):
        return Intent("browser.page_search", {"query": engine[2].strip('"«»“”'),
                      "submit": True, "site": engine[1]}, 1.0, lang, text)
    for pattern in (_SCOPE_FIRST, _VERB_FIRST, _TEXT_FIRST, _GENERIC_AFTER):
        match = pattern.fullmatch(body)
        if not match:
            continue
        query = match["query"].strip()
        if quoted := re.fullmatch(r"(" + _QUOTED + r")[.!?]*", query):
            query = quoted[1][1:-1]
        groups = match.groupdict()
        site = next((groups[key].strip(' "«»“”') for key in ("ru_site", "ru_host", "en_site") if groups.get(key)), "")
        if not query or site.casefold() in {"браузера", "браузере", "browser"} or query.casefold().startswith("браузера "):
            return None
        return Intent("browser.page_search",
                      {"query": query, "submit": bool(submit) or match["verb"].casefold() in _SUBMIT_VERBS,
                       **({"site": site} if site else {})}, 1.0, lang, text)

    body = cleaned.rstrip(" .!?")
    site = browser = ""
    scoped = False
    if match := _SITE.fullmatch(body):
        body, site = match.groups()
        scoped = True
    elif match := _TARGET.fullmatch(body):
        target = match[2].casefold()
        if target in {"браузере", "браузер", "browser", "the browser", "этой вкладке", "this tab"}:
            body, scoped = match[1], True
        elif browser := browser_id(target):
            body, scoped = match[1], True

    if not scoped and body.casefold() in {"поставь музыку на паузу", "пауза музыки", "воспроизведи музыку"}:
        return Intent("media.control", {"action": _ACTIONS[body.casefold()]}, 1.0, lang, text)
    action = _ACTIONS.get(body.casefold().replace("ё", "е"))
    if action is None and scoped:
        existing = parse_interaction(body)
        if existing and existing.name in {"media.control", "browser.video_control"}:
            action = existing.slots["action"]
    if not action:
        return None
    return Intent("browser.video_control", {"action": action, **({"browser": browser} if browser else {}),
                  **({"site": site} if site else {})}, 1.0, lang, text)
