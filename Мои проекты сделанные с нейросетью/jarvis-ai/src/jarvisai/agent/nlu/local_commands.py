"""Explicit local commands with arguments preserved before utterance splitting."""
from __future__ import annotations

import re

from jarvisai.agent.nlu.normalize import detect_lang, parse_number
from jarvisai.core.types import Intent

_TIMER_SET = re.compile(r"^(?:(?:поставь|запусти|установи)\s+)?таймер(?:\s+на)?\s+(.+)$|"
                        r"^set\s+(?:a\s+|the\s+)?timer\s+(?:for\s+)?(.+)$", re.I)
_TIMER_NAME = re.compile(r'\s+(?:под названием|с именем|назови|named|called)\s+(.+)$', re.I)
_TIMER_CANCEL = re.compile(r"^(?:отмени|останови)\s+таймер(?:\s+(.+))?$|"
                           r"^cancel\s+(?:the\s+)?timer(?:\s+(.+))?$", re.I)
_TIMER_STATUS = re.compile(r"^сколько осталось(?:\s+времени)?\s+на таймере(?:\s+(.+))?$|"
                           r"^how much time(?: is)? left on (?:the )?timer(?:\s+(.+))?$", re.I)
_DURATION = re.compile(r"(?P<count>\d{1,7}|(?:[^\W\d_]+[ -]){0,3}?[^\W\d_]+)\s+"
                       r"(?P<unit>час(?:а|ов)?|ч|минут(?:а|ы|у)?|мин|секунд(?:а|ы|у)?|сек|"
                       r"сутки|суток|день|дня|дней|days?|hours?|hrs?|minutes?|mins?|seconds?|secs?)\.?(?=\s|,|$)", re.I)
_CLIPBOARD_READ = re.compile(r"^(?:что\s+в\s+буфере\s+обмена|прочитай\s+буфер(?:\s+обмена)?|"
                             r"what(?:'s| is)\s+in\s+the\s+clipboard|read\s+(?:the\s+)?clipboard)$", re.I)
_CLIPBOARD_WRITE = re.compile(r"^(?:скопируй|запиши)\s+в\s+буфер(?:\s+обмена)?(?::[ \t]*|\s+)"
                              r"|^copy\s+to\s+(?:the\s+)?clipboard(?::[ \t]*|\s+)", re.I)
_FILE_READ = re.compile(r"^(?:прочитай\s+файл|read\s+(?:the\s+)?file)\s+(.+)$", re.I)
_FILE_WRITE = re.compile(r'^(?:запиши\s+в\s+файл|write\s+to\s+(?:the\s+)?file)\s+'
                          r'(?P<path>.+?)(?:\s+текст\s*:|\s+text\s*:|:\s)(?:[ \t]*)(?P<content>.*)$',
                          re.I | re.S)
_WAKE = re.compile(r"^\s*(?:джарвис|jarvis)[,\s]+", re.I)
_PRIVATE = frozenset({"system.get_clipboard", "system.set_clipboard", "files.read_file", "files.write_file"})


def _duration_seconds(text: str) -> int:
    remaining = text.strip()
    total = 0
    seen = set()
    while remaining:
        match = _DURATION.match(remaining)
        if not match:
            return 0
        count = match["count"].casefold()
        words = count.replace("-", " ").split()
        numeric = int(count) if count.isdecimal() else parse_number(" ".join(words))
        # Do not silently accept prose or an unexpected extra value in a duration.
        if numeric is None or (not count.isdecimal() and any(parse_number(word) is None for word in words)):
            return 0
        unit = match["unit"].casefold()
        if unit.startswith(("сут", "д", "day")):
            multiplier = 86_400
        elif unit.startswith(("ч", "h")):
            multiplier = 3600
        elif unit.startswith(("м", "m")):
            multiplier = 60
        else:
            multiplier = 1
        if multiplier in seen:
            return 0
        seen.add(multiplier)
        total += numeric * multiplier
        remaining = re.sub(r"^(?:и|and)\s+", "", remaining[match.end():].lstrip(" ,"), flags=re.I)
    return total


def _unquote(value: str) -> str:
    return value.strip().strip('"«»“”')


def parse_local_command(text: str, lang: str | None = None) -> Intent | None:
    raw = _WAKE.sub("", text).lstrip()
    plain = raw.rstrip().rstrip("?!").rstrip()
    lang = "ru" if re.match(r"[а-яё]", plain, re.I) else lang or detect_lang(plain)

    def intent(name, **slots):
        return Intent(name, slots, 1.0, lang, text)

    if m := _CLIPBOARD_WRITE.match(raw):
        return intent("system.set_clipboard", text=raw[m.end():])
    if _CLIPBOARD_READ.fullmatch(plain.rstrip(".")):
        return intent("system.get_clipboard")
    if m := _FILE_WRITE.fullmatch(raw):
        return intent("files.write_file", path=_unquote(m["path"]), content=m["content"])
    if m := _FILE_READ.fullmatch(plain):
        return intent("files.read_file", path=_unquote(m[1]))
    for pattern, name in ((_TIMER_CANCEL, "system.cancel_timer"), (_TIMER_STATUS, "system.timer_status")):
        if m := pattern.fullmatch(plain.rstrip(".")):
            return intent(name, name_filter=_unquote(m[1] or m[2] or ""))
    if m := _TIMER_SET.fullmatch(plain):
        duration = m[1] or m[2]
        named = _TIMER_NAME.search(duration)
        name = _unquote(named[1]) if named else ""
        return intent("system.set_timer", seconds=_duration_seconds(duration[:named.start()] if named else duration),
                      name_filter=name)
    return None


def protected_command_text(text: str) -> str:
    command = parse_local_command(text)
    if command is None or command.name not in _PRIVATE:
        return text
    labels = {
        "system.get_clipboard": ("Прочитай буфер обмена", "Read clipboard"),
        "system.set_clipboard": ("Скопируй текст в буфер обмена", "Copy text to clipboard"),
        "files.read_file": ("Прочитай текстовый файл", "Read text file"),
        "files.write_file": ("Запиши текстовый файл", "Write text file"),
    }
    return labels[command.name][command.lang == "en"]
