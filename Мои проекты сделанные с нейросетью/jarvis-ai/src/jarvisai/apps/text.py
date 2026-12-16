"""Нормализация названий приложений и окон (ru/en). Без зависимостей — безопасно для импорта из NLU.

Ключевые функции:
* ``fold``       — регистр, «ё», пунктуация, пробелы;
* ``tokens``     — значимые слова без служебных («приложение», «окно», «the», «my» ...);
* ``ru_stem``    — грубое снятие падежных окончаний («дискорда», «в телеграме» → «дискорд», «телеграм»);
* ``phonetic``   — общий фонетический ключ для кириллицы и латиницы («дискорд» ≈ «discord»).
"""
from __future__ import annotations

import re
import unicodedata

NOISE = frozenset({
    "app", "application", "program", "software", "window", "windows_", "the", "my", "a", "an", "please",
    "приложение", "приложения", "приложению", "приложением", "программа", "программу", "программы",
    "прогу", "окно", "окна", "окне", "окну", "окном", "мой", "моя", "мою", "мое", "моё", "мне",
    "пожалуйста", "плиз", "этот", "эту", "это", "в", "во", "на", "с", "со", "из", "и", "to", "in", "on", "of",
})
# Слова «лаунчер/launcher» НЕ шум: «Minecraft» и «Minecraft Launcher» — разные приложения.

_RU_ENDINGS = tuple(sorted((
    "ами", "ями", "ого", "ему", "ому", "ыми", "ами", "ом", "ем", "ой", "ей", "ам", "ям", "ах", "ях",
    "ою", "ею", "ую", "юю", "ое", "ее", "ых", "их", "ого", "а", "я", "у", "ю", "е", "ы", "и", "о",
), key=len, reverse=True))

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i",
    "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
    "у": "u", "ф": "f", "х": "k", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "",
    "э": "e", "ю": "yu", "я": "ya",
}


def fold(value: object) -> str:
    """Нижний регистр, ё→е, всё кроме букв/цифр → пробел."""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold().replace("ё", "е")
    text = text.replace("_", " ").replace(".exe", " ")
    return " ".join(re.sub(r"[^0-9a-zа-я]+", " ", text).split())


def tokens(value: object, *, keep_noise: bool = False) -> tuple[str, ...]:
    words = fold(value).split()
    if keep_noise:
        return tuple(words)
    kept = tuple(w for w in words if w not in NOISE)
    return kept or tuple(words)


def ru_stem(token: str) -> str:
    """Снять одно падежное окончание у кириллического слова (основа ≥ 3 букв)."""
    if not re.fullmatch(r"[а-я]+", token):
        return token
    for ending in _RU_ENDINGS:
        if token.endswith(ending) and len(token) - len(ending) >= 3:
            return token[: -len(ending)]
    return token


def stem_tokens(value: object) -> tuple[str, ...]:
    return tuple(ru_stem(t) for t in tokens(value))


def phonetic(token: str) -> str:
    """Фонетический ключ: кириллица → латиница, затем свёртка английских написаний."""
    s = "".join(_TRANSLIT.get(ch, ch) for ch in fold(token).replace(" ", ""))
    s = re.sub(r"c(?=[eiy])", "s", s)
    for src, dst in (("ck", "k"), ("ph", "f"), ("ea", "i"), ("ee", "i"), ("oo", "u"), ("qu", "kv"),
                     ("x", "ks"), ("w", "v"), ("c", "k"), ("q", "k"), ("y", "i"), ("j", "zh"), ("h", "")):
        s = s.replace(src, dst)
    s = re.sub(r"[aeiou]+", lambda m: m.group(0)[0], s)   # гласные группы сжимаем
    return re.sub(r"(.)\1+", r"\1", s)


def phonetic_name(value: object) -> str:
    return " ".join(phonetic(t) for t in stem_tokens(value))


def has_cyrillic(value: str) -> bool:
    return bool(re.search(r"[а-яА-ЯёЁ]", value or ""))


def phonetic_variants(value: object) -> list[frozenset[str]]:
    """Для каждого слова — множество фонетических ключей (со снятым окончанием и без)."""
    out = []
    for t in tokens(value):
        out.append(frozenset({phonetic(t), phonetic(ru_stem(t))} - {""}))
    return out
