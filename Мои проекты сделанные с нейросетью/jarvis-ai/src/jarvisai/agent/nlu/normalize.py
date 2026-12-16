"""Нормализация текста, язык, числительные. Без зависимостей: работает в рантайме Core."""
from __future__ import annotations

import re
import unicodedata

_WAKE = re.compile(
    r"^(?:(?:эй|ну|а|и|привет|здравствуй|здравствуйте|hello|hi|so|hey|ok|okay)"
    r"[\s,]+)*(?:джарвис|джарвиз|jarvis)\b[\s,.!:;-]*", re.I
)
_FILLER = re.compile(r"^(?:(?:пожалуйста|пожалуста|плиз|ну|а|и|слушай|давай|можешь|можешь\s+ты|ты\s+можешь|"
                     r"мне|теперь|а\s+теперь|там|please|kindly|now|then|can\s+you|could\s+you|would\s+you|"
                     r"i\s+want\s+you\s+to|i\s+need\s+you\s+to)\b[\s,]*)+", re.I)
_PUNCT = re.compile(r"[^\w\s%+.:/@#-]", re.U)


def light(text: str) -> str:
    """Лёгкая очистка с сохранением регистра и «ё»: по ней режутся слоты (имена не искажаются)."""
    t = " ".join(text.split())
    without_wake = _WAKE.sub("", t)
    # A standalone greeting such as "hello Jarvis" is not an empty command.
    # Strip the wake phrase only when an actual utterance follows it.
    if without_wake.strip():
        t = without_wake
    return _FILLER.sub("", t).strip(" ,;")


def normalize(text: str) -> str:
    """Для классификатора: нижний регистр, без пунктуации, числа цифрами."""
    t = _PUNCT.sub(" ", light(text).lower().replace("ё", "е"))
    t = re.sub(r"(?<!\w)[.:/-]+|[.:/-]+(?!\w)", " ", t)
    return " ".join(numbers_to_digits(t.split()))



_HESITATIONS = {"э", "ээ", "эээ", "э-э", "эм", "мм", "м-м", "uh", "um", "erm", "hmm"}
_NEGATION_TOKENS = {"не", "ни", "нет", "no", "not", "never", "dont", "don't"}


def _bare_word(token: str) -> str:
    return re.sub(r"^[^\w]+|[^\w]+$", "", token, flags=re.UNICODE).casefold().replace("ё", "е")


def _similar_restart(left: str, right: str) -> bool:
    """True when two adjacent words look like a false start followed by its correction."""
    a, b = _bare_word(left), _bare_word(right)
    if len(a) < 3 or len(b) < 3:
        return False
    common = 0
    for x, y in zip(a, b):
        if x != y:
            break
        common += 1
    return common >= 3 and common / min(len(a), len(b)) >= 0.60


def normalize_spoken_utterance(text: str) -> str:
    """Conservatively clean common ASR disfluencies without changing command meaning.

    Handles hyphenated/separated stutters, immediate repetitions, hesitation sounds and
    self-corrections such as ``какой, ой, какая``. Negation words are never collapsed.
    The original transcript is kept by Jarvis Core in its conversation context; this
    function only prepares the text used for intent and slot extraction.
    """
    value = unicodedata.normalize("NFC", str(text or "")).strip()
    if not value:
        return ""

    word = r"[A-Za-zА-Яа-яЁё]+"
    # A single recognized token can contain a partial word followed by its correction.
    value = re.sub(
        rf"(?<!\w)({word})[-–—]({word})(?!\w)",
        lambda m: m.group(2) if (
            len(m.group(1)) <= 5 and m.group(2).casefold().startswith(m.group(1).casefold())
        ) else m.group(0),
        value,
    )

    tokens = value.split()
    out: list[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        core = _bare_word(token)
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        nxt_core = _bare_word(nxt) if nxt else ""

        if core in _HESITATIONS:
            i += 1
            continue

        # ``как какой ой какая``: discard the abandoned form and the correction marker.
        if core == "ой" and out and nxt and _similar_restart(out[-1], nxt):
            out.pop()
            i += 1
            continue
        # An interjection is not an actionable command argument.
        if core == "ой":
            i += 1
            continue

        if core and core not in _NEGATION_TOKENS and nxt_core:
            # ``отк открой``, ``бра браузер`` and repeated words are typical Vosk stutters.
            if (2 <= len(core) <= 4 and len(nxt_core) > len(core)
                    and nxt_core.startswith(core) and core not in _NEGATION_TOKENS):
                i += 1
                continue
            if core == nxt_core and core not in _NEGATION_TOKENS and not core.isdigit():
                i += 1
                continue

        out.append(token)
        i += 1

    return " ".join(out).strip(" ,;")

def detect_lang(text: str) -> str:
    cyr = sum("а" <= c <= "я" or c in "ёЁ" or "А" <= c <= "Я" for c in text)
    lat = sum("a" <= c.lower() <= "z" for c in text)
    return "ru" if cyr >= lat else "en"


_RU_UNITS = {"ноль": 0, "нуль": 0, "один": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
             "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10, "одиннадцать": 11,
             "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16,
             "семнадцать": 17, "восемнадцать": 18, "девятнадцать": 19}
_RU_TENS = {"двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50, "шестьдесят": 60,
            "семьдесят": 70, "восемьдесят": 80, "девяносто": 90}
_EN_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
             "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
            "eighty": 80, "ninety": 90}
_UNITS = {**_RU_UNITS, **_EN_UNITS}
_TENS = {**_RU_TENS, **_EN_TENS}
_HUNDRED = {"сто", "hundred"}


def numbers_to_digits(words: list[str]) -> list[str]:
    """«пятьдесят пять» → «55», «сто» → «100»; остальное не трогает."""
    out: list[str] = []
    i = 0
    while i < len(words):
        w = words[i]
        if w in _HUNDRED or (w in _TENS or w in _UNITS):
            val, used = _read_number(words, i)
            out.append(str(val))
            i += used
        else:
            out.append(w)
            i += 1
    return out


def _read_number(words: list[str], i: int) -> tuple[int, int]:
    w = words[i]
    if w in _HUNDRED:
        return 100, 1
    if w in _TENS:
        if i + 1 < len(words) and words[i + 1] in _UNITS and 0 < _UNITS[words[i + 1]] < 10:
            return _TENS[w] + _UNITS[words[i + 1]], 2
        return _TENS[w], 1
    return _UNITS[w], 1


def parse_number(text: str) -> int | None:
    """Первое число в тексте: цифры или слова (ru/en). None, если чисел нет."""
    m = re.search(r"\d+", text)
    if m:
        return int(m.group())
    words = text.lower().replace("ё", "е").split()
    for i, w in enumerate(words):
        if w in _HUNDRED or w in _TENS or w in _UNITS:
            return _read_number(words, i)[0]
    return None
