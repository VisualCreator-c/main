"""Exact commands reserved for interrupting an assistant reply."""
import re

STOP_PHRASES = {
    "ru": ("стоп", "остановись", "отстань", "стопэ", "стоп э", "стопе",
           "иди нахуй", "иди на хуй", "завались", "отвали", "завали ебало"),
    "en": ("stop",),
}
WAKE_NAMES = {"джарвис", "jarvis"}
_COMMAND_STOPS = {"хватит", "отмена", "останови сценарий", "останови макрос", "stop workflow", "stop macro"}


def phrase(text: str) -> str:
    return " ".join(re.findall(r"\[unk\]|[a-zа-я0-9]+", text.casefold().replace("ё", "е")))


def is_stop(text: str, *, full_command: bool = False) -> bool:
    words = phrase(text)
    return any(words in phrases for phrases in STOP_PHRASES.values()) or full_command and words in _COMMAND_STOPS
