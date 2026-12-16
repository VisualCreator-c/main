"""Explicit variants of everyday commands and named window arrangements."""
from __future__ import annotations

import re

from jarvisai.agent.nlu.normalize import light
from jarvisai.agent.nlu.slots import resolve_app
from jarvisai.core.types import Intent

_READ_QUERIES = (
    (r"(?:какое окно (?:сейчас )?активно|что у меня сейчас открыто|"
     r"(?:назови|покажи) (?:заголовок|название) (?:текущего|активного) окна|"
     r"what (?:window|app) is (?:currently )?(?:active|in front)|(?:show|tell me) the active window)",
     "window.active_info", {}),
    (r"(?:сколько (?:ещ[её] )?(?:осталось )?(?:заряда|процентов (?:заряда|на батарее|на аккумуляторе))|"
     r"(?:проверь|покажи|скажи) (?:уровень )?заряд(?: батареи| аккумулятора)?|"
     r"(?:what(?:'s| is)|show|check) (?:the )?battery (?:level|charge)|how much battery (?:is )?left)",
     "system.info", {"what": "battery"}),
    (r"(?:сколько (?:ещ[её] )?свободного места на (?:диске|компьютере)|"
     r"сколько места (?:осталось|свободно) на диске|покажи свободное место на диске|"
     r"how much (?:free )?disk space (?:is )?(?:left|available)|show free disk space)",
     "system.info", {"what": "disk"}),
    (r"(?:сними (?:это|текущее|активное) окно|сделай снимок (?:текущего|этого) окна|"
     r"take a (?:screen)?shot of (?:this|the active|the current) window)",
     "system.screenshot", {"region": "window"}),
)
_READ_PATTERNS = [(re.compile(pattern, re.I), intent, args) for pattern, intent, args in _READ_QUERIES]
_NAMED_DISK = re.compile(
    r"(?:(?:сколько (?:ещ[её] )?свободного места|сколько места (?:осталось|свободно)|"
    r"покажи свободное место) на диске|"
    r"(?:how much (?:free )?(?:disk )?space(?: is)?(?: left| available)?|"
    r"(?:show|check) (?:the )?free (?:disk )?space) on (?:the )?(?:drive|disk)) ([a-z]):?")
_LEAD = re.compile(r"^(?:можешь|сможешь|мог бы ты|пожалуйста|(?:could|can|would) you(?: please)?|please)\s+", re.I)
_PAIR = re.compile(
    r"^(?:(?:поставь|размести|расположи) (.+?) и (.+?) рядом|(?:put|place) (.+?) and (.+?) side by side)$", re.I)
_SIDES = re.compile(
    r"^(?:поставь|размести|перенеси|перемести) (.+?) (?:(?:в|на) (левую|правую) половину(?: экрана)?|"
    r"(слева|справа)(?: на экране)?)$|"
    r"^(?:put|move|snap) (.+?) (?:to|on) (?:the )?(left|right)(?: half(?: of the screen)?)?$", re.I)
_CHECK_APP = re.compile(
    r"^(?:(?:проверь|скажи),? )?(?:запущен(?:а|о)? ли|работает ли) (.+)$|"
    r"^(?:check (?:if|whether) |is )(.+?) (?:is )?running$", re.I)
_REQUEST = re.compile(
    r"^(?:(?:мне )?(?:нужно|надо)|помоги(?: мне)?|я хочу) +"
    r"(открыть|запустить|свернуть|развернуть|найти|показать|переключиться на) +", re.I)
_IMPERATIVES = {
    "открыть": "открой", "запустить": "запусти", "свернуть": "сверни", "развернуть": "разверни",
    "найти": "найди", "показать": "покажи", "переключиться на": "переключись на",
}
_REFERENCE = re.compile(r"(?:его|е[её]|it)", re.I)


def _clean(text: str) -> str:
    return _LEAD.sub("", light(text).rstrip(" .!?"))


def _app(value: str) -> str:
    return resolve_app(value.strip(' "«»'))


def normalize_desktop_request(text: str) -> str:
    # Apply only to the explicit opening words; filenames and prompts stay untouched.
    cleaned = light(text)
    match = _REQUEST.match(cleaned)
    return _IMPERATIVES[match[1].casefold()] + " " + cleaned[match.end():] if match else text


def parse_desktop_phrase(text: str, lang: str) -> Intent | None:
    clean = _clean(text)
    if match := _NAMED_DISK.fullmatch(clean.casefold()):
        return Intent("system.info", {"what": "disk", "drive": match[1].upper()}, 1.0, lang, text)
    for pattern, name, args in _READ_PATTERNS:
        if pattern.fullmatch(clean):
            return Intent(name, dict(args), 1.0, lang, text)
    if match := _CHECK_APP.fullmatch(clean):
        name = _app(match[1] or match[2])
        if name:
            return Intent("workflow.check_app", {"app": name}, 1.0, lang, text)
    if match := _SIDES.fullmatch(clean):
        target, half, side, en_target, en_side = match.groups()
        target = target or en_target
        left = (half or side or en_side).casefold() in ("левую", "слева", "left")
        name = "window.tile_left" if left else "window.tile_right"
        args = {} if _REFERENCE.fullmatch(target) else {"app": _app(target)}
        return Intent(name, args, 1.0, lang, text)
    return None


def parse_window_pair(text: str, lang: str) -> list[Intent] | None:
    match = _PAIR.fullmatch(_clean(text))
    if match is None:
        return None
    first, second = [_app(value) for value in match.groups() if value]
    if not first or not second or first == second:
        return None
    return [Intent("window.tile_left", {"app": first}, 1.0, lang, text),
            Intent("window.tile_right", {"app": second}, 1.0, lang, text)]
