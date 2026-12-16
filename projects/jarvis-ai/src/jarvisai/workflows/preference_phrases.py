"""Parse direct statements and questions about preferences without executing their contents."""
from __future__ import annotations

import re

from jarvisai.agent.nlu.normalize import detect_lang

PREFIX = "предпочтение: "
_CATEGORIES = {
    "фильм": "фильм", "фильмы": "фильм", "кино": "фильм", "movie": "фильм", "film": "фильм", "movies": "фильм",
    "сериал": "сериал", "сериалы": "сериал", "show": "сериал", "series": "сериал",
    "игра": "игра", "игру": "игра", "игры": "игра", "игр": "игра", "game": "игра", "games": "игра",
    "цвет": "цвет", "цвета": "цвет", "color": "цвет", "colour": "цвет",
    "музыка": "музыка", "музыку": "музыка", "песня": "музыка", "песню": "музыка", "music": "музыка", "song": "музыка",
    "блюдо": "еда", "еда": "еда", "еду": "еда", "food": "еда", "dish": "еда",
    "книга": "книга", "книгу": "книга", "книги": "книга", "book": "книга", "books": "книга",
}
_CATEGORY = "|".join(_CATEGORIES)
_GREETING = re.compile(r"^(?:привет|здравствуй(?:те)?|добрый (?:день|вечер)|hi|hello|hey)\b[,.!\s]+", re.I)
_REMEMBER = re.compile(r"^(?:запомни(?:,? что)?|remember(?: that)?)\s+", re.I)
_LIKE = re.compile(r"^(?:мне (?:нрав(?:ится|ятся)|очень нрав(?:ится|ятся))|я (?:люблю|предпочитаю)|"
                   r"i (?:really like|like|love|prefer))\s+(.+)$", re.I)
_FAVORITE = re.compile(rf"^(?:мой|моя|моё|мое|my)\s+(?:любим[а-яё]*|favou?rite)\s+({_CATEGORY})"
                       r"\s*(?:[—–:=-]|это\s+|is\s+|\s)\s*(.+)$", re.I)
_QUESTION = re.compile(rf"^(?:какой|какая|какое|какие|какую)\s+(?:({_CATEGORY})\s+(?:мне нрав(?:ится|ятся)|я люблю(?: больше всего)?)|мой любимый\s+({_CATEGORY})|"
                       rf"моя любимая\s+({_CATEGORY}))$|^what(?: is|'s) my favou?rite\s+({_CATEGORY})$|"
                       rf"^what\s+({_CATEGORY})\s+do i like$", re.I)


def preference_phrase(text: str) -> tuple[str, str, str, str] | None:
    """Return action, category, value, and language for a supported utterance."""
    clean = " ".join(text.split())
    clean = re.sub(r"^(?:(?:эй|hey),?\s+)?(?:джарвис|jarvis)[ ,:.!–—]+", "", clean, flags=re.I)
    clean = _GREETING.sub("", clean).strip()
    lang = detect_lang(clean)
    query = clean.rstrip(".!? ").casefold()
    if query in {"что мне нравится", "что я люблю", "какие у меня предпочтения", "what do i like", "what are my preferences"}:
        return "show", "", "", lang
    if match := _QUESTION.fullmatch(query):
        return "show", _CATEGORIES[next(x for x in match.groups() if x)], "", lang
    if clean.endswith("?"):
        return None
    clean = _REMEMBER.sub("", clean)
    if match := _FAVORITE.fullmatch(clean):
        category, value = _CATEGORIES[match[1].casefold()], match[2]
    elif match := _LIKE.fullmatch(clean):
        value = re.sub(r"^the\s+", "", match[1], flags=re.I)
        first, _, rest = value.partition(" ")
        category = _CATEGORIES.get(first.casefold(), "")
        if category and rest:
            value = rest
    else:
        return None
    value = value.strip(" .!?«»\"")
    if not 1 <= len(value) <= 180 or not value.isprintable() or any(token in value for token in ("{{", "}}", "`")):
        return None
    return "save", category or "другое", value, lang
