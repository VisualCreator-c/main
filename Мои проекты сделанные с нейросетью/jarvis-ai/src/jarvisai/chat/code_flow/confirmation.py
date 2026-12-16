"""Strict natural-language confirmation parser (Stage 6.4C). No Qt, no LLM.

A reply counts as a confirmation ONLY when the WHOLE message is a short yes/no/cancel phrase
(optionally naming which pending request is meant). Anything longer or different is an ordinary
message, so "да, расскажи про циклы" never approves anything. The parser only classifies text typed
by the user; the application decides whether a pending request exists.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class Reply(str, Enum):
    YES = "yes"
    NO = "no"
    CANCEL = "cancel"


@dataclass(frozen=True)
class ParsedReply:
    kind: Reply
    index: int | None = None        # 1-based number the user named ("да 2")
    language: str | None = None     # "python" | "javascript" when the user named a language
    all_requests: bool = False      # "отмена всех"


_YES = frozenset({
    "да", "давай", "ага", "угу", "запускай", "запусти", "запустить", "выполняй", "выполни", "выполнить",
    "да запускай", "да запусти", "да выполняй", "да выполни", "давай запускай", "yes", "y", "yep", "yeah",
    "run", "run it", "execute", "go", "go ahead", "yes run", "yes run it", "sure", "confirm", "подтверждаю",
    "да подтверждаю", "запускаем", "да запускаем", "поехали",
})
_NO = frozenset({
    "нет", "не надо", "не нужно", "не запускай", "не выполняй", "не запускать", "не выполнять", "не стоит",
    "нет не надо", "нет не нужно", "нет не запускай", "no", "n", "nope", "dont", "do not", "dont run", "do not run",
    "no dont", "no thanks", "no thank you", "reject", "отклонить", "отклоняю", "не хочу", "нет спасибо",
})
_CANCEL = frozenset({
    "отмена", "отмени", "отменить", "отменяй", "отменяю", "cancel", "stop", "стоп", "прекрати", "остановись",
    "остановить", "останови", "abort", "хватит", "отмена отмена",
})
_FILLER = frozenset({
    "его", "ее", "это", "код", "пожалуйста", "плиз", "please", "it", "the", "code", "сейчас", "теперь", "тогда",
    "программу", "скрипт", "script", "program", "all", "now", "thanks", "спасибо", "ладно",
})
_ORDINALS = {"первый": 1, "первое": 1, "первую": 1, "первого": 1, "первая": 1, "first": 1, "1st": 1,
             "второй": 2, "второе": 2, "вторую": 2, "второго": 2, "вторая": 2, "second": 2, "2nd": 2,
             "третий": 3, "третье": 3, "третью": 3, "третьего": 3, "третья": 3, "third": 3, "3rd": 3}
_LANGS = {"python": "python", "питон": "python", "пайтон": "python", "пито": "python", "py": "python",
          "javascript": "javascript", "js": "javascript", "джаваскрипт": "javascript", "джаваскриптовый": "javascript",
          "node": "javascript", "nodejs": "javascript", "ноду": "javascript"}
_ALL = frozenset({"все", "всё", "всех", "всего", "оба", "обе", "both", "everything"})
_NUMBER = re.compile(r"^(?:№|#)?(\d{1,2})$")
_PUNCT = re.compile(r"[^\w\s№#]", re.UNICODE)
MAX_WORDS = 7
MAX_CHARS = 60


def normalize(text: str) -> list[str]:
    value = str(text or "").strip().lower().replace("ё", "е").replace("’", "").replace("'", "")
    value = _PUNCT.sub(" ", value)
    return value.split()


def parse_reply(text: str) -> ParsedReply | None:
    """Return the parsed reply, or None when the message is not a pure confirmation/refusal/cancel."""
    raw = str(text or "")
    if not raw.strip() or len(raw) > MAX_CHARS or "\n" in raw.strip() or "```" in raw:
        return None
    words = normalize(raw)
    if not words or len(words) > MAX_WORDS:
        return None
    index: int | None = None
    language: str | None = None
    everything = False
    rest: list[str] = []
    for word in words:
        if word in _FILLER:
            continue
        number = _NUMBER.match(word)
        if number:
            if index is not None:
                return None
            index = int(number.group(1))
        elif word in _ORDINALS:
            if index is not None:
                return None
            index = _ORDINALS[word]
        elif word in _LANGS:
            language = _LANGS[word]
        elif word in _ALL:
            everything = True
        else:
            rest.append(word)
    phrase = " ".join(rest)
    if phrase in _CANCEL:
        kind = Reply.CANCEL
    elif phrase in _NO:
        kind = Reply.NO
    elif phrase in _YES:
        kind = Reply.YES
    else:
        return None
    if everything and kind is Reply.YES:
        return None                      # "запусти все" is never a single approval
    if index is not None and index < 1:
        return None
    return ParsedReply(kind, index, language, everything)
