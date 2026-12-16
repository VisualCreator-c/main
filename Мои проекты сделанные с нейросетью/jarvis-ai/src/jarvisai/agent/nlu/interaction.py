"""Conservative, reusable RU/EN media and explicit-browser command routing.

This parser handles *actions*, not a service-specific workflow. Targets must be
recognised exactly: fuzzy guesses are deliberately excluded from side effects.
"""
from __future__ import annotations

import re

from jarvisai.core.types import Intent
from jarvisai.agent.nlu.slots import site_url

# Browser aliases are shared with the concrete browser tool.  This is not an
# arbitrary command/executable launcher: unfamiliar names are not guessed.
BROWSERS: dict[str, tuple[str, ...]] = {
    "chrome": ("chrome", "google chrome", "хром", "хроме", "гугл хром", "гугл хроме"),
    "edge": ("edge", "microsoft edge", "эдж", "эдже", "майкрософт эдж"),
    "firefox": ("firefox", "mozilla firefox", "файрфокс", "фаерфокс", "файрфоксе", "фаерфоксе", "мозилла"),
    "yandex_browser": ("yandex browser", "yandex", "яндекс", "яндексе", "яндекс браузер", "яндекс браузере"),
    "opera": ("opera", "опера", "опере"), "opera_gx": ("opera gx", "опера gx", "опера джикс"),
    "brave": ("brave", "brave browser", "брейв", "браве"),
    "vivaldi": ("vivaldi", "вивальди"), "chromium": ("chromium", "хромиум"),
    "arc": ("arc", "arc browser", "арк"),
    "waterfox": ("waterfox",), "librewolf": ("librewolf",),
    "zen": ("zen", "zen browser"), "thorium": ("thorium",),
}

_BROWSER_BY_ALIAS = {alias: key for key, aliases in BROWSERS.items() for alias in (*aliases, key.replace('_', ' '))}
_OPEN_SITE_IN_BROWSER = re.compile(
    r"^(?:открой|открыть|перейди\s+на|зайди\s+на|open|visit|go\s+to)\s+"
    r"(?:(?:сайт|страницу|site|website)\s+)?(.+?)\s+(?:в|во|через|in|using|with)\s+"
    r"(?:(?:браузере|браузер|browser)\s+)?(.+?)$", re.I)
_BROWSER_NOUN = re.compile(r"(?:\s+(?:браузере|браузер|browser))$", re.I)
_YOUTUBE_SEARCH = re.compile(
    r"^(.+?)\s+(?:и\s+|and\s+)(?:найди|поищи|find|search\s+for)\s+"
    r"(?:там\s+|there\s+)?(?:(?:песня|песню|трек|видео|ролик|song|video)\s+)?(.+)$", re.I)
_FIRST_VIDEO = re.compile(r"^(?:запусти|включи|открой|play|open)\s+"
                          r"(?:перв(?:ое|ый|ую)\s+(?:видео|ролик|результат)|first\s+(?:video|result))$", re.I)


def browser_id(name: str) -> str | None:
    raw = " ".join(str(name).strip().casefold().replace("ё", "е").split())
    raw = _BROWSER_NOUN.sub("", raw).strip()
    if raw.startswith("браузере ") or raw.startswith("браузер ") or raw.startswith("browser "):
        raw = raw.split(" ", 1)[1]
    return _BROWSER_BY_ALIAS.get(raw)


def parse_interaction(text: str) -> Intent | None:
    clean = " ".join(str(text or "").strip().strip(".!? ").split())
    low = clean.casefold().replace("ё", "е")
    lang = "ru" if re.search(r"[а-я]", low) else "en"

    m = _FIRST_VIDEO.fullmatch(clean)
    if m:
        return Intent("browser.first_result", {}, 1.0, lang, clean)
    m = _OPEN_SITE_IN_BROWSER.fullmatch(clean)
    if m:
        # An explicit site + search is a single safe navigation, not a browser
        # name containing words like "and find".
        search = _YOUTUBE_SEARCH.fullmatch(clean)
        if search:
            opened = _OPEN_SITE_IN_BROWSER.fullmatch(search[1])
            if opened and site_url(opened[1]) == "https://www.youtube.com":
                browser = browser_id(opened[2])
                query = search[2].strip().strip('"«»“”')
                if browser and 0 < len(query) <= 300:
                    return Intent("browser.youtube_search_in", {"browser": browser, "query": query}, 1.0, lang, clean)
        browser = browser_id(m[2])
        url = site_url(m[1])
        if browser:
            if url:
                return Intent("browser.open_url", {"url": url, "browser": browser}, 1.0, lang, clean)
            # Do not search the web or invent an address for an unknown site.
            return Intent("browser.unknown_site", {"site_name": m[1], "browser": browser}, 1.0, lang, clean)
        if url:
            return Intent("browser.unknown_browser", {"browser_name": m[2]}, 1.0, lang, clean)

    # Global Windows media session commands. Stop is a separate key from pause.
    media: dict[str, str] = {
        "пауза": "pause", "поставь на паузу": "pause", "приостанови воспроизведение": "pause",
        "продолжи воспроизведение": "play", "возобнови воспроизведение": "play",
        "следующий трек": "next", "следующая песня": "next", "следующую песню": "next", "следующую музыку": "next",
        "включи следующий трек": "next", "переключи на следующий трек": "next",
        "предыдущий трек": "previous", "предыдущая песня": "previous",
        "включи предыдущий трек": "previous",
        "pause music": "pause", "pause playback": "pause", "resume music": "play",
        "play music": "play", "next track": "next", "next song": "next",
        "previous track": "previous", "previous song": "previous",
        "stop music": "stop", "stop playback": "stop",
    }
    for action, endings in {
        "play": ("включи музыку", "продолжи музыку", "возобнови музыку", "включи воспроизведение"),
        "pause": ("останови музыку", "приостанови музыку", "останови воспроизведение", "выключи музыку"),
        "stop": ("полностью останови музыку",),
    }.items():
        media.update({v: action for v in endings})
    if low in media:
        return Intent("media.control", {"action": media[low]}, 1.0, lang, clean)

    # Browser video controls are not routed to the *global* media session;
    # they need a verified browser/window and an accessible player control.
    requested_browser = ""
    target_match = re.fullmatch(r"(.+?)\s+(?:в|во|через|in|using)\s+(.+)", low, re.I)
    if target_match:
        match_id = browser_id(target_match[2])
        if match_id:
            low, requested_browser = target_match[1], match_id
    video = {
        "включи видео": "play", "продолжи видео": "play", "возобнови видео": "play",
        "поставь видео на паузу": "pause", "останови видео": "pause", "выключи видео": "pause",
        "пауза видео": "pause", "следующее видео": "next", "следующий ролик": "next", "перелистни видео": "next",
        "перелистай видео": "next", "перелистни следующее видео": "next", "переключи видео": "next",
        "включи следующее видео": "next", "запусти следующее видео": "next",
        "переключи на следующее видео": "next", "предыдущее видео": "previous",
        "включи предыдущее видео": "previous",
        "пролистай видео вниз": "scroll_down", "листани видео вниз": "scroll_down",
        "пролистай видео вверх": "scroll_up", "листани видео вверх": "scroll_up",
        "пролистай страницу вниз": "scroll_down", "прокрути страницу вниз": "scroll_down",
        "пролистай страницу вверх": "scroll_up", "прокрути страницу вверх": "scroll_up",
        "play video": "play", "pause video": "pause", "next video": "next",
        "previous video": "previous", "scroll down": "scroll_down", "scroll up": "scroll_up",
    }.get(low)
    if video:
        return Intent("browser.video_control", {"action": video, **({"browser": requested_browser} if requested_browser else {})}, 1.0, lang, clean)
    return None
