"""Файловые команды: «создай Python файл», расширение по умолчанию, «открой заметки в VS Code».

Только разбор текста — исполнение остаётся в ``tools.builtin`` (создание без перезаписи, политика путей).
Имена файлов и аргументы пользователя сохраняются дословно; расширение ``.txt`` добавляется только если
пользователь не назвал своего (``with_default_extension``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from jarvisai.agent.nlu.slots import APPS, SITES
from jarvisai.understanding.appmatch import AppUnderstanding

# Слова-типы перед «файл»: «создай Python файл» → расширение .py, имя спросим.
FILE_TYPE_EXT: dict[str, str] = {
    "python": "py", "питон": "py", "пайтон": "py", "пайсон": "py",
    "javascript": "js", "джаваскрипт": "js", "джава скрипт": "js", "js": "js",
    "json": "json", "джейсон": "json", "html": "html", "хтмл": "html", "css": "css", "ксс": "css",
    "markdown": "md", "маркдаун": "md", "csv": "csv", "yaml": "yaml", "xml": "xml",
    "текстовый": "txt", "текстовую": "txt", "text": "txt",
}
_ADJ = r"(?:новый|новую|пустой|new|empty)"
_TYPE_ALT = "|".join(sorted((re.escape(k) for k in FILE_TYPE_EXT), key=len, reverse=True))
CREATE_LEAD = (
    r"(?:создай|создать|сделай|сделать|подготовь|create|make|write)\s+"
    r"(?:(?:мне|me|a|an)\s+)?"
    rf"(?:{_ADJ}\s+)*"
    rf"(?:(?P<ftype>{_TYPE_ALT})\s+)?"
    rf"(?:{_ADJ}\s+)*"
    r"(?:файл|документ|file|document)\b"
)
CREATE_RE = re.compile(CREATE_LEAD, re.I)

_FILE_WORDS = {"файл", "файла", "файлы", "документ", "file", "document", "мой", "моя", "мою", "my", "the", "этот",
               "тот", "заметку"}
_SEP = re.compile(r"\s+(?:в|во|с\s+помощью|через|при\s+помощи|in|with|using|via)\s+", re.I)
_OPEN_VERB = re.compile(r"^(?:открой|открыть|запусти|запустить|отредактируй|измени|open|launch|edit)\s+(?P<rest>.+)$",
                        re.I | re.S)

# Редакторы, в которых осмысленно открывать текстовые/кодовые файлы. Браузеры и мессенджеры сюда не входят:
# «открой youtube в chrome» не должно превращаться в открытие файла.
EDITOR_IDS = frozenset({"vscode", "notepad", "notepadpp", "sublime", "pycharm"})


@lru_cache(maxsize=1)
def _static_apps() -> AppUnderstanding:
    return AppUnderstanding(None)             # только статические алиасы: подтверждения каталогом тут нет


def with_default_extension(name: str, file_type: str = "") -> str:
    """«заметки» → «заметки.txt»; «tool» + тип py → «tool.py»; имя с настоящим расширением не меняется."""
    value = str(name or "").strip()
    if not value:
        return value
    tail = value.rsplit(".", 1)[-1] if "." in value else ""
    if tail and re.fullmatch(r"[A-Za-z0-9_+-]{1,10}", tail) and re.search(r"[A-Za-z]", tail):
        return value
    ext = file_type if file_type in set(FILE_TYPE_EXT.values()) else "txt"
    return f"{value}.{ext}"


def has_explicit_extension(name: str) -> bool:
    return with_default_extension(name) == str(name or "").strip()


def file_type_of(word: str) -> str:
    return FILE_TYPE_EXT.get(str(word or "").casefold(), "")


def resolve_editor(text: str) -> str:
    """Название редактора → id из APPS (vscode, notepad…) или пустая строка. Только уверенные совпадения."""
    spoken = str(text or "").strip().strip(" .,!?")
    if not spoken:
        return ""
    from jarvisai.agent.nlu.slots import resolve_app
    canon = resolve_app(spoken)
    if canon in EDITOR_IDS:
        return canon
    match = _static_apps().interpret(spoken)
    cand = match.candidate
    if match.status in {"found", "confirm"} and match.score >= 0.85 and cand is not None and cand.canonical in EDITOR_IDS:
        return cand.canonical
    return ""


def _clean_file_part(raw: str) -> str:
    words = [w for w in raw.strip(" .,!?").split() if w.casefold() not in _FILE_WORDS]
    return " ".join(words).strip(" \"'«»“”")


def _is_app_or_site(value: str) -> bool:
    low = value.casefold().strip()
    from jarvisai.agent.nlu.slots import resolve_app
    if resolve_app(value) in APPS:
        return True
    return any(low in {n.casefold() for n in names} for _url, names in SITES.values())


@dataclass(frozen=True)
class OpenWith:
    file_name: str                 # с расширением по умолчанию («заметки.txt»)
    file_stem: str                 # как сказал пользователь
    explicit_extension: bool
    editor: str                    # id из APPS
    file_missing: bool = False     # сказано только «файл» — имя нужно спросить


def parse_open_with(text: str) -> OpenWith | None:
    """«открой заметки в вижуал студио код» → файл «заметки.txt», редактор vscode.

    Срабатывает, только если редактор уверенно распознан среди текстовых редакторов, а «файл» не является
    известным приложением или сайтом. Иначе возвращает None, и фраза идёт обычным путём («открой youtube в chrome»).
    """
    m = _OPEN_VERB.match(str(text or "").strip())
    if not m:
        return None
    rest = m.group("rest")
    for sep in _SEP.finditer(rest):
        file_part, editor_part = rest[:sep.start()], rest[sep.end():]
        editor = resolve_editor(editor_part)
        if not editor:
            continue
        name = _clean_file_part(file_part)
        if not name:
            return OpenWith("", "", False, editor, file_missing=True)
        if _is_app_or_site(name) and not re.search(r"\.[A-Za-z0-9]{1,8}$", name):
            return None
        explicit = has_explicit_extension(name)
        return OpenWith(with_default_extension(name), name, explicit, editor)
    return None
