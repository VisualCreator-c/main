"""Explicit, typed requests shared by dictation, the command chat and planning."""
from __future__ import annotations

import re
from dataclasses import dataclass

from jarvisai.agent.nlu.normalize import light, parse_number
from jarvisai.core.types import Intent

_ORDINALS = (
    r"перв(?:ый|ую|ое|ой|ого)|first", r"втор(?:ой|ую|ое|ого)|second",
    r"трет(?:ий|ью|ье|ьей|ьего)|third", r"четверт(?:ый|ую|ое|ой|ого)|fourth",
    r"пят(?:ый|ую|ое|ой|ого)|fifth", r"шест(?:ой|ую|ое|ого)|sixth",
    r"седьм(?:ой|ую|ое|ого)|seventh", r"восьм(?:ой|ую|ое|ого)|eighth",
    r"девят(?:ый|ую|ое|ой|ого)|ninth", r"десят(?:ый|ую|ое|ой|ого)|tenth",
)
_NUMBER = r"(?:\d{1,3}(?:-?(?:й|я|ая|ую|ой|st|nd|rd|th))?|" + "|".join(_ORDINALS) + ")"
_ROLES = {
    "site": r"сайт(?:а)?|website|site|результат(?:а)?|result",
    "button": r"кнопк\w*|button",
    "hyperlink": r"ссылк\w*|link",
    "tabitem": r"вкладк\w*|tab",
    "edit": r"пол(?:е|я|ю)|field",
    "item": r"пункт\w*|item",
    "checkbox": r"флаж\w*|чекбокс\w*|checkbox",
    "heading": r"заголов\w*|heading",
    "": r"элемент\w*|control|element",
}
_ROLE = "|".join(_ROLES.values())
_ORDINAL = re.compile(
    rf"(?P<verb>открой|нажми(?:\s+на)?|выбери|переключись\s+на|open|click|select|"
    rf"что\s+(?:написано\s+на|за)|как\s+называется|прочитай|назови|read|what\s+is)\s+"
    rf"(?:the\s+)?(?:(?P<i>{_NUMBER})\s+(?P<r>{_ROLE})|(?P<role>{_ROLE})\s+(?:номер\s+|number\s+)?"
    rf"(?P<index>{_NUMBER}))(?:\s+(?:в\s+окне|in\s+(?:the\s+)?window)\s+(?P<window>.+))?$", re.I)
_BARE_SITE = re.compile(rf"(?P<index>{_NUMBER})\s+(?:{_ROLES['site']})", re.I)
_READ_NUMBER = re.compile(
    r"(?:какое\s+(?:число|цифра)|какая\s+цифра|прочитай\s+(?:число|цифру)|"
    r"what\s+number|read\s+the\s+number|что\s+написано|what\s+does\s+it\s+say)"
    r"(?:\s+(?:написано|видно|стоит|is\s+(?:shown|written)|is))?\s+"
    r"(?P<region>(?:(?:в|на|in|at)\s+(?:the\s+)?)?(?:верхн\w+|нижн\w+)\s+"
    r"(?:лев\w+|прав\w+)\s+угл\w+|(?:в|на)\s+(?:лев\w+|прав\w+)\s+(?:верхн\w+|нижн\w+)\s+угл\w+|"
    r"(?:сверху|вверху|снизу|внизу)\s+(?:слева|справа)|"
    r"(?:слева|справа)\s+(?:сверху|вверху|снизу|внизу)|"
    r"(?:(?:in|at)\s+(?:the\s+)?)?(?:top|bottom)[ -](?:left|right)(?:\s+corner)?)"
    r"(?:\s+(?:на\s+экране|on\s+the\s+screen))?"
    r"(?:\s+(?:в\s+окне|in\s+(?:the\s+)?window)\s+(?P<window>.+))?$", re.I)
_FIND_SITES = re.compile(r"(?:найди|поищи|покажи|find|list|show)\s+(?:сайты|сайтов|ссылки|результаты|"
                         r"sites|links|results)(?:\s+(?:по запросу|про|по|для|about|for|on))?\s+(.+)", re.I)
_LOOKUP_SITE = re.compile(r"(?:перейди на|зайди на|go to|visit)\s+(.+)", re.I)
_COUNT = (rf"(?:{_NUMBER}|один|одна|две|два|три|четыре|пять|шесть|семь|восемь|девять|десять|"
          r"one|two|three|four|five|six|seven|eight|nine|ten)")
_UNIT = r"(?:сери(?:ю|я|и)|эпизод(?:е|а)?|episode)"
_SEASON = rf"(?:(?P<season>{_COUNT})\s+сезон[ае]?|(?:сезон|season)\s+(?P<season2>{_COUNT}))"
_EPISODE = rf"(?:(?P<episode>{_COUNT})\s+{_UNIT}|{_UNIT}\s+(?P<episode2>{_COUNT}))"
_EPISODE_OPEN = re.compile(r"^(?:открой|включи|запусти|воспроизведи|open|play|start)\s+(.+)$", re.I)
_EPISODE_REMEMBER = re.compile(r"^(?:запомни|remember)\s*(?:[:,]\s*)?(?:что\s+|that\s+)?(.+)$", re.I)
_EPISODE_ASK = re.compile(r"(?:на какой серии|на каком эпизоде|какая серия была последней|what episode|which episode)"
                          r"(?:\s+(.*))?", re.I)
_RECALL_VERB = re.compile(r"(?<!\w)(?:(?:я|мы|он|она)\s+)?(?:остановил(?:ся|ась|ись)|закончил(?:и)?)\b|"
                           r"\b(?:did (?:i|we) stop(?: at)?|(?:i|we) stopped(?: at)?|was i on)\b", re.I)
_STOPPED = re.compile(
    r"(?:(?:я|мы|i|we)\s+)?(?:остановил(?:ся|ась|ись)\s+на|stopped\s+at)\s+", re.I)
_PREVIEW_LABEL = re.compile(
    r"\b(?:трейлер\w*|тизер\w*|обзор\w*|реакци\w*|нарезк\w*|отрыв\w*|анонс\w*|"
    r"trailer\w*|teaser\w*|recap\w*|reaction\w*|preview\w*|review\w*|clips?)\b", re.I)
_MEDIA_PREFIX = re.compile(r"^(?:(?:в|у|сериал[ае]?|фильм[ае]?|in|of|from|for|the show|show|series)\s+)+", re.I)
_REFERENCES = {"этого фильма", "этого сериала", "этот сериал", "этот фильм", "него", "нем", "там", "этом сериале",
               "этом фильме", "this show", "this series", "it"}
_TRIM = ' .!?«»"\''


def ordinal(raw: str) -> int:
    value = light(raw)
    if digits := re.fullmatch(r"(\d{1,3})(?:-?(?:й|я|ая|ую|ой|st|nd|rd|th))?", value, re.I):
        return int(digits[1])
    for index, form in enumerate(_ORDINALS, 1):
        if re.fullmatch(form, value, re.I):
            return index
    return (parse_number(value) or 0) if re.fullmatch(r"[a-zа-яё]+", value, re.I) else 0


@dataclass(frozen=True)
class Episode:
    title: str
    number: int
    season: int = 0


def _episode(value: str) -> Episode | None:
    matched_season = re.search(rf"(?<!\w){_SEASON}(?!\w)", value, re.I)
    if matched_season:
        season = ordinal(matched_season["season"] or matched_season["season2"])
        value = value[:matched_season.start()] + " " + value[matched_season.end():]
    else:
        season = 0
    found = re.search(rf"(?<!\w){_EPISODE}(?!\w)", value, re.I)
    if not found:
        return None
    number = ordinal(found["episode"] or found["episode2"])
    value = value[:found.start()] + " " + value[found.end():]
    title = _MEDIA_PREFIX.sub("", " ".join(value.strip(" :,—-").split())).strip(_TRIM)
    return Episode(title, number, season) if 1 <= number <= 999 and len(title) <= 68 else None


def title_reference(value: str) -> bool:
    return not value or light(value).casefold().strip(_TRIM).removeprefix("именно ") in _REFERENCES


def task_intent(text: str, lang: str) -> Intent | None:
    clean = light(text).strip(" .?!")
    if match := _READ_NUMBER.fullmatch(clean):
        area = match["region"].casefold()
        vertical = "bottom" if re.search(r"нижн|снизу|внизу|bottom", area) else "top"
        horizontal = "right" if re.search(r"прав|right", area) else "left"
        return Intent("ui.read_region", {
            "region": f"{vertical}_{horizontal}", "numbers": bool(re.search(r"число|цифр|number", clean)),
            "window": (match["window"] or "").strip(_TRIM),
        }, 1.0, lang, text)
    if match := _ORDINAL.fullmatch(clean):
        word = match["r"] or match["role"]
        role = next(role for role, pattern in _ROLES.items() if re.fullmatch(pattern, word, re.I))
        verb = match["verb"].casefold()
        reading = verb.startswith(("что", "как", "прочитай", "назови", "read", "what"))
        return Intent("web.open_result" if role == "site" else "ui.ordinal", {
            "index": ordinal(match["i"] or match["index"]), "read": reading,
            **({"window": (match["window"] or "").strip(_TRIM), "control_type": role} if role != "site" else {}),
        }, 1.0, lang, text)
    if match := _BARE_SITE.fullmatch(clean):
        return Intent("web.open_result", {"index": ordinal(match["index"]), "read": False}, 1.0, lang, text)
    if match := _FIND_SITES.fullmatch(clean):
        return Intent("web.search_results", {"query": match[1]}, 1.0, lang, text)
    if match := _EPISODE_REMEMBER.fullmatch(clean):
        if episode := _episode(_STOPPED.sub("", match[1], count=1)):
            return Intent("memory.episode_save", vars(episode), 1.0, lang, text)
    if match := _EPISODE_ASK.fullmatch(clean):
        title = " ".join(_RECALL_VERB.sub(" ", match[1] or "").split())
        return Intent("memory.episode_read", {"title": _MEDIA_PREFIX.sub("", title).strip(_TRIM)}, 1.0, lang, text)
    if match := _EPISODE_OPEN.fullmatch(clean):
        if episode := _episode(match[1]):
            return Intent("media.episode", vars(episode), 1.0, lang, text)
    if target := spoken_site_name(clean):
        from jarvisai.agent.nlu.slots import SITES, site_url
        url = site_url(target)
        slots = {"url": url} if url else {"site_name": target}
        for site, (_, aliases) in SITES.items():
            if target.casefold() in {site, *(alias.casefold() for alias in aliases)}:
                slots["site"] = site
                break
        return Intent("web.open_site", slots, 1.0, lang, text)
    return None


def spoken_site_name(text: str) -> str:
    from jarvisai.agent.nlu.normalize import detect_lang
    from jarvisai.agent.nlu.windowcmd import _WINDOW_NOUN, parse_window_command

    clean = light(text).strip(" .?!")
    match = _LOOKUP_SITE.fullmatch(clean)
    if not match:
        return ""
    target = match[1].strip(_TRIM)
    if explicit := re.match(r"^(?:сайт|веб-сайт|website|site)\s+", target, re.I):
        return target[explicit.end():].strip(_TRIM)
    if _WINDOW_NOUN.search(target) or parse_window_command(clean, detect_lang(clean)) is not None:
        return ""
    return target


def matches_episode(label: str, expected: Episode) -> bool:
    # Search-result titles distinguish full episodes from previews and commentary.
    if _PREVIEW_LABEL.search(label):
        return False
    match = _episode(label.casefold().replace("ё", "е"))
    if match is None or match.number != expected.number or (expected.season and match.season != expected.season):
        return False
    title = re.escape(light(expected.title).strip(_TRIM))
    return bool(title and re.search(rf"(?<!\w){title}(?!\w)", light(label), re.I))
