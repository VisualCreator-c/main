"""Фонетическое сравнение слов ru/en без внешних зависимостей и без словаря фраз.

Идея: ASR записывает английские названия по-русски («вижуал студио код», «майнкрафт лаунж»), а каталог
хранит их латиницей. Оба написания приводятся к общему «скелету» согласных-классов, поэтому
``лаунж`` ≈ ``launch`` ≈ ``launcher`` (с разной степенью близости), а ``майнкрафт`` ≈ ``minecraft``.

* ``skeleton``  — согласные, сгруппированные в классы (б/п, в/ф, г/к/х, д/т, с/з, ч/ш/ж); гласные отброшены;
* ``vowel_key`` — тот же ключ с грубыми гласными (используется как слабое дополнение);
* ``token_similarity`` — 0..1; ``lev_similarity`` — нормированное расстояние Левенштейна.

Всё детерминировано, быстро (короткие строки, кэш) и пригодно для вызова в потоке Core.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "J", "з": "z", "и": "i",
    "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
    "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "C", "ш": "S", "щ": "S", "ъ": "", "ь": "", "ы": "i",
    "э": "e", "ю": "u", "я": "a",
}
# Классы согласных: сходно звучащие (и часто путаемые ASR) буквы дают один символ.
# Все шипящие/свистящие (с, з, ж, ш, ч, щ) — один класс: «лаунж» ≈ «launch», «вижуал» ≈ «visual».
_CLASS = {
    "b": "p", "p": "p", "v": "f", "f": "f", "g": "k", "k": "k", "h": "k", "q": "k",
    "d": "t", "t": "t", "s": "s", "z": "s", "J": "s", "S": "s", "C": "s",
    "m": "m", "n": "n", "l": "l", "r": "r",
}
_VOWELS = set("aeiouy")
_COARSE_VOWEL = {"a": "a", "o": "a", "e": "i", "i": "i", "y": "i", "u": "u"}


def _clean(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold().replace("ё", "е")
    return re.sub(r"[^0-9a-zа-я+]+", "", text)


def _latin_to_phonemes(word: str) -> str:
    """Грубые английские правила чтения → тот же алфавит, что и у кириллицы."""
    s = word
    for src, dst in (("tch", "C"), ("sch", "S"), ("chr", "kr"), ("ch", "C"), ("sh", "S"), ("ph", "f"),
                     ("ck", "k"), ("th", "t"), ("wh", "v"), ("gh", ""), ("kn", "n"), ("dg", "J"),
                     ("ee", "i"), ("oo", "u"), ("ou", "u"), ("ea", "i"), ("ai", "e"), ("ay", "e")):
        s = s.replace(src, dst)
    s = re.sub(r"c(?=[eiy])", "s", s)
    s = s.replace("c", "k").replace("x", "ks").replace("w", "v").replace("j", "J")
    return s


@lru_cache(maxsize=8192)
def phonemes(value: object) -> str:
    """Слово → строка фонем (кириллица и латиница в одном алфавите). Цифры и «+» сохраняются."""
    word = _clean(value)
    if not word:
        return ""
    out: list[str] = []
    for part in re.findall(r"[а-я]+|[a-z]+|[0-9]+|\+", word):
        if "а" <= part[0] <= "я":
            out.append("".join(_CYR.get(ch, ch) for ch in part))
        elif part[0].isalpha():
            out.append(_latin_to_phonemes(part))
        else:
            out.append(part)
    return "".join(out)


@lru_cache(maxsize=8192)
def skeleton(value: object) -> str:
    """Согласные-классы без гласных, без подряд идущих повторов."""
    out: list[str] = []
    for ch in phonemes(value):
        if ch in _VOWELS:
            continue
        mapped = _CLASS.get(ch, ch)
        if not out or out[-1] != mapped:
            out.append(mapped)
    return "".join(out)


@lru_cache(maxsize=8192)
def vowel_key(value: object) -> str:
    out: list[str] = []
    for ch in phonemes(value):
        mapped = _COARSE_VOWEL.get(ch) or _CLASS.get(ch, ch)
        if not out or out[-1] != mapped:
            out.append(mapped)
    return "".join(out)


@lru_cache(maxsize=32768)
def levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def lev_similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    return 1.0 - levenshtein(a, b) / max(len(a), len(b))


@lru_cache(maxsize=32768)
def token_similarity(a: str, b: str) -> float:
    """0..1: насколько два слова звучат одинаково. Короткие слова сравниваются строго."""
    ca, cb = _clean(a), _clean(b)
    if not ca or not cb:
        return 0.0
    if ca == cb:
        return 1.0
    sa, sb = skeleton(ca), skeleton(cb)
    va, vb = vowel_key(ca), vowel_key(cb)
    if min(len(sa), len(sb)) < 2:
        # «вс»/«vs», «я»/«ya»: у коротких слов скелет бесполезен — нужен почти точный ключ с гласными.
        return round(0.9 * lev_similarity(va, vb), 4) if lev_similarity(va, vb) >= 0.75 else 0.0
    return round(0.7 * lev_similarity(sa, sb) + 0.3 * lev_similarity(va, vb), 4)


def joined_skeleton(tokens: list[str] | tuple[str, ...]) -> str:
    return skeleton("".join(tokens))


def raw_edit_distance(a: str, b: str) -> int:
    """Расстояние по буквам (для проверки глаголов: «открой»/«закрой» различаются двумя буквами)."""
    return levenshtein(_clean(a), _clean(b))
