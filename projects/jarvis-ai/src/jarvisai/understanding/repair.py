"""Восстановление «скелета» команды после ASR: глагол и существительное-тип («фал» → «файл»).

Принципы (почему это не «гигантский словарь фраз»):
* чинится только *командный скелет* — глагол в начале и слово-тип после глагола создания;
  названия приложений разбираются отдельно (``appmatch``), а аргументы пользователя не трогаются вообще;
* защищённые фрагменты (кавычки, пути, имена файлов с точкой, числа, URL, аббревиатуры, CamelCase,
  всё после «с текстом …») никогда не изменяются;
* слово заменяется только если оно **не** является известной формой какого-либо глагола/типа, отличается
  не более чем на одну (для длинных — две) буквы и однозначно ближе к одной форме. «открой» и «закрой»
  различаются двумя буквами, поэтому известная форма одного никогда не «чинится» в другую;
* слитно/раздельно: «за пусти» → «запусти», «от крой» → «открой».
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from jarvisai.understanding.phonetics import raw_edit_distance

VERBS: dict[str, tuple[str, ...]] = {
    "open": ("открой", "открыть", "открывай", "запусти", "запустить", "запускай", "включи", "включить",
             "open", "launch", "start", "run"),
    "close": ("закрой", "закрыть", "закрывай", "заверши", "close", "quit", "exit"),
    "create": ("создай", "создать", "сделай", "сделать", "подготовь", "create", "make"),
    "minimize": ("сверни", "свернуть", "minimize"),
    "maximize": ("разверни", "развернуть", "maximize"),
    "click": ("нажми", "кликни", "click", "press"),
    "find": ("найди", "найти", "поищи", "find", "search"),
    "type": ("напечатай", "введи", "впиши", "напиши", "type"),
    # Остальные известные команды: нужны, чтобы «верни» не «починилось» в «сверни» (одна буква разницы).
    "restore": ("верни", "восстанови", "reopen", "restore"),
    "refresh": ("обнови", "перезагрузи", "refresh", "reload"),
    "show": ("покажи", "show", "проанализируй", "inspect", "analyze"),
    "go": ("перейди", "переключи", "переключись", "switch", "go"),
    "select": ("выбери", "заполни", "активируй", "поставь", "увеличь", "уменьши", "select", "choose", "fill",
               "activate", "zoom", "reset", "set", "increase", "decrease", "приблизь", "отдалить", "сбрось",
               "поиск", "ищи", "удали", "delete", "скопируй", "copy", "вставь", "paste", "сохрани", "save",
               "перемести", "move", "скачай", "download", "запиши", "выключи", "turn"),
}
_VERB_FORM = {form: family for family, forms in VERBS.items() for form in forms}
# Чинить можно только ДО основных команд; остальные семейства лишь защищают известные слова от «починки».
_TARGET_FAMILIES = ("open", "close", "create", "minimize", "maximize", "click", "find", "type")
_REPAIR_TARGETS = {form: fam for fam, forms in VERBS.items() if fam in _TARGET_FAMILIES for form in forms}

FILE_NOUNS = ("файл", "файла", "файлы", "документ", "file", "document")
FOLDER_NOUNS = ("папку", "папка", "папки", "folder", "directory")
_NOUN_FORM = {n: "file" for n in FILE_NOUNS} | {n: "folder" for n in FOLDER_NOUNS}

_CONTENT_MARKER = re.compile(r"\b(?:с\s+(?:таким\s+)?(?:текстом|содержимым|содержанием)|и\s+(?:запиши|напиши)|"
                             r"with\s+(?:the\s+)?(?:content|text)|containing)\b", re.I)
_FILLERS = frozenset({"пожалуйста", "плиз", "ну", "а", "и", "давай", "слушай", "мне", "теперь", "please", "now",
                      "then", "can", "you", "could", "would", "so", "ok", "okay", "hey", "эй", "привет",
                      "джарвис", "джарвиз", "jarvis"})
_PROTECTED = re.compile(r"[0-9./\\:@_#+~=\"'«»“”<>]")


@dataclass(frozen=True)
class Edit:
    old: str
    new: str
    kind: str                      # verb | file_noun | split_verb


@dataclass(frozen=True)
class Repair:
    text: str
    edits: tuple[Edit, ...] = ()
    verb_family: str = ""

    @property
    def changed(self) -> bool:
        return bool(self.edits)


def _is_protected(token: str) -> bool:
    core = token.strip(",.;!?")
    if not core:
        return True
    if _PROTECTED.search(core):
        return True
    if len(core) >= 2 and core.isupper() and core.isascii():         # VS, OBS, PHP: технические идентификаторы
        return True
    if re.search(r"[a-z][A-Z]", core):                               # CamelCase
        return True
    return False


def _bare(token: str) -> str:
    return re.sub(r"^[^\w]+|[^\w]+$", "", token, flags=re.U).casefold().replace("ё", "е")


def _closest(token: str, forms: dict[str, str] | tuple[str, ...], *, min_len: int) -> str | None:
    """Единственная ближайшая форма в пределах допуска; None при неоднозначности/слишком большом расстоянии."""
    if len(token) < min_len:
        return None
    limit = 1 if len(token) <= 7 else 2
    scored = sorted((raw_edit_distance(token, form), form) for form in forms)
    if not scored or scored[0][0] > limit or scored[0][0] == 0:
        return None
    best_dist, best = scored[0]
    families = {(_VERB_FORM.get(f) or _NOUN_FORM.get(f)) for d, f in scored if d <= best_dist}
    if len(families) > 1:
        return None                                                    # равноудалён от разных действий — не гадаем
    return best


def repair_command(text: str) -> Repair:
    """Чинит глагол в начале и слово-тип после глагола создания. Всё остальное возвращается как есть."""
    source = str(text or "")
    marker = _CONTENT_MARKER.search(source)
    head, tail = (source[:marker.start()], source[marker.start():]) if marker else (source, "")
    tokens = head.split(" ")
    edits: list[Edit] = []
    # позиция глагола: первое слово, не являющееся «вежливым» наполнителем
    idx = next((i for i, t in enumerate(tokens) if t and _bare(t) not in _FILLERS), None)
    if idx is None:
        return Repair(source)
    family = ""
    word = tokens[idx]
    bare = _bare(word)
    if _bare(word) in _VERB_FORM:
        family = _VERB_FORM[bare]
    elif not _is_protected(word):
        fixed = None if any(bare.startswith(v) and len(v) >= 5 for v in _VERB_FORM) else _closest(bare, _REPAIR_TARGETS, min_len=5)
        nxt = tokens[idx + 1] if idx + 1 < len(tokens) else ""
        if fixed:
            tokens[idx] = _preserve_case(word, fixed)
            edits.append(Edit(word, tokens[idx], "verb"))
            family = _VERB_FORM[fixed]
        elif nxt and not _is_protected(nxt) and bare not in _VERB_FORM and _bare(nxt) not in _VERB_FORM:
            joined = bare + _bare(nxt)
            fixed = _closest(joined, _REPAIR_TARGETS, min_len=5) or (joined if joined in _REPAIR_TARGETS else None)
            # «за пусти» → «запусти»: оба куска короткие и сами не являются самостоятельными командами
            if fixed and len(bare) <= 4 and len(_bare(nxt)) <= 5:
                tokens[idx] = fixed
                del tokens[idx + 1]
                edits.append(Edit(f"{word} {nxt}", fixed, "split_verb"))
                family = _VERB_FORM[fixed]
    if family == "create":
        for j in range(idx + 1, min(len(tokens), idx + 5)):
            tok = tokens[j]
            b = _bare(tok)
            if not b or b in _NOUN_FORM or _is_protected(tok):
                if b in _NOUN_FORM:
                    break
                continue
            fixed = _closest(b, _NOUN_FORM, min_len=3)
            if fixed and _NOUN_FORM[fixed] == "file":
                tokens[j] = _preserve_case(tok, fixed)
                edits.append(Edit(tok, tokens[j], "file_noun"))
                break
            if fixed:                       # «папку» не подменяем на файл и наоборот: оставляем как есть
                break
    return Repair(" ".join(tokens) + tail, tuple(edits), family)


def _preserve_case(original: str, replacement: str) -> str:
    return replacement.capitalize() if original[:1].isupper() else replacement
