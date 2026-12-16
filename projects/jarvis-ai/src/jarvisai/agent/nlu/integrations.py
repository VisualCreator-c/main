"""Explicit commands that need to stay together before generic clause splitting."""
from __future__ import annotations

import re

from jarvisai.core.types import Intent

_HAPP = r"(?:happ(?:\s+(?:proxy|vpn))?|хапп?|хэпп?|хаб)"
_WAKE = re.compile(r"^(?:джарвис|жарвис|jarvis)(?:\s*[,!:]\s*|\s+)", re.I)
_POLITE = re.compile(r"^(?:пожалуйста|please)(?:\s*,\s*|\s+)", re.I)
_HAPP_RU = r"(?:подключись|подключи|подключиться|запусти|включи)"
_HAPP_SERVER = r"(?:к\s+)?(?:серверу?|профил[ью])"
_PLAY_RU = r"(?:включи|поставь|запусти|проиграй|воспроизведи)"
_MEDIA_RU = r"(?:песню|трек|музыку|видео|ролик)"
_MEDIA_EN = r"(?:(?:the|a)\s+)?(?:song|track|music|video)"
_FIRST_RU = r"перв(?:ый|ое|ую)(?:\s+(?:сайт|результат|видео|ролик|песню|трек|ссылку))?"
_VOLUME_ONLY = frozenset({"погромче", "громче", "потише", "тише", "louder", "quieter"})
_EXTRA_ACTION = re.compile(
    r"\s*(?:;|,\s*(?:не\s+|но\s+)|\s+(?:а\s+)?(?:потом|затем)\s+|"
    r"\s+(?:но|и|but|and)\s+(?:не\s+|don't\s+|don’t\s+|do\s+not\s+|"
    r"открой\b|запусти\b|закрой\b|включи\b|выключи\b|open\b|close\b|play\b))",
    re.I,
)
_HAPP_COMMANDS = (
    ("ru", rf"(?:открой|запусти)\s+{_HAPP}\s*,?\s*(?:и\s+)?{_HAPP_RU}\s+{_HAPP_SERVER}\s+(.+)"),
    ("ru", rf"{_HAPP_RU}\s+в\s+{_HAPP}\s+{_HAPP_SERVER}\s+(.+)"),
    ("ru", rf"{_HAPP_RU}\s+{_HAPP_SERVER}\s+(.+?)\s+в\s+{_HAPP}"),
    ("ru", rf"(?:в\s+)?{_HAPP}(?:\s*,\s*|\s+){_HAPP_RU}\s+{_HAPP_SERVER}\s+(.+)"),
    ("en", rf"(?:(?:open|launch)\s+{_HAPP}\s+and\s+)?connect\s+to\s+(?:(?:server|profile)\s+)?(.+?)\s+(?:in|using|on)\s+{_HAPP}"),
    ("en", rf"(?:open|launch)\s+{_HAPP}\s+and\s+connect\s+to\s+(?:(?:server|profile)\s+)?(.+)"),
)
_MEDIA_COMMANDS = (
    ("ru", rf"(?:найди|поищи)\s+{_MEDIA_RU}\s+(.+?)(?:\s*,\s*(?:и\s+)?|\s+и\s+)"
           rf"(?:{_PLAY_RU}(?:\s+(?:е[её]|его|{_FIRST_RU}|{_MEDIA_RU}))?"
           rf"|(?:открой|{_PLAY_RU})\s+{_FIRST_RU}\s+и\s+{_PLAY_RU}(?:\s+{_MEDIA_RU})?)"),
    ("ru", rf"{_PLAY_RU}\s+{_MEDIA_RU}\s+(.+?)(?:\s+на\s+(?:youtube|ютубе))?"),
    ("en", rf"(?:find|search\s+for)\s+{_MEDIA_EN}\s+(.+?)\s+and\s+play(?:\s+(?:it|the\s+first\s+result))?"),
    ("en", rf"play\s+{_MEDIA_EN}\s+(.+?)(?:\s+on\s+youtube)?"),
)
_COMMANDS = tuple(
    (re.compile(pattern, re.I), intent, lang, slot)
    for intent, slot, commands in (
        ("app.happ_connect", "profile", _HAPP_COMMANDS),
        ("web.play_media", "query", _MEDIA_COMMANDS),
    )
    for lang, pattern in commands
)


def parse_integration_command(text: str) -> Intent | None:
    clean = _POLITE.sub("", _WAKE.sub("", text.strip()))
    clean = clean.rstrip(".!?").rstrip()
    for pattern, name, lang, slot in _COMMANDS:
        match = pattern.fullmatch(clean)
        if match is None:
            continue
        captured = match[1].strip()
        if name == "web.play_media" and captured.casefold() in _VOLUME_ONLY:
            continue
        arg = captured.strip('"«»“”').strip()
        if arg and not _EXTRA_ACTION.search(arg):
            return Intent(name, {slot: arg}, 1.0, lang, text)
    return None
