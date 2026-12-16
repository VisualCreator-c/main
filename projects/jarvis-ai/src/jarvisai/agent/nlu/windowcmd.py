"""Естественные команды окон и «мне нужен X» — детерминированно, на словарях, а не на списке фраз.

Разбор: [вежливость] ГЛАГОЛ [предлог] ЦЕЛЬ [хвост]. Глагол задаёт действие (словарь ниже), цель разрешает
``slots.resolve_app`` (падежи, алиасы). Возвращает ``None``, если фраза не похожа на команду окна/запуска —
тогда работает прежний конвейер (классификатор), поэтому существующее поведение не меняется.
Безопасность: без слова «окно/window» цель обязана быть известным приложением (для
restore/focus/show/close) — иначе «восстанови вкладку» или «покажи файлы» не станут командой окна.
"""
from __future__ import annotations

import re

from jarvisai.agent.nlu import slots
from jarvisai.core.types import Intent

_I = re.I
_POLITE = re.compile(
    r"^(?:(?:ну\s+|а\s+ну\s+|так\s+)?(?:ты\s+)?(?:можешь|можете|сможешь|сможете|не\s+мог(?:ла)?\s+бы\s+ты|мог(?:ла)?\s+бы\s+ты|"
    r"будь\s+добр|давай|пожалуйста|плиз|слушай|эй|jarvis|джарвис)[\s,]+|"
    r"(?:hey\s+|ok\s+)?(?:can|could|would|will)\s+you\s+(?:please\s+)?|please\s+|kindly\s+|i\s+want\s+you\s+to\s+|let's\s+)+", _I)
_TAIL = re.compile(r"\s*(?:пожалуйста|плиз|сейчас|please|now|for\s+me|мне)\s*$", _I)

_VERBS: dict[str, re.Pattern[str]] = {
    "minimize": re.compile(r"^(?:сверни\w*|свернуть|сворачивай\w*|минимизир\w+|minimi[sz]e|spryach\w*|спрячь|скрой|убери)\b", _I),
    "maximize": re.compile(r"^(?:разверни\w*|развернуть|раскрой|максимизир\w+|maximi[sz]e)\b", _I),
    "restore": re.compile(r"^(?:восстанов\w+|верни|restore|unminimi[sz]e)\b", _I),
    "close": re.compile(r"^(?:закрой\w*|закрыть|close|shut)\b", _I),
    "focus": re.compile(r"^(?:переключ\w+|перейд\w+|перейти|покажи\w*|показать|выведи|выдвинь|брось|активируй\w*|активировать|"
                        r"сфокусируйся|фокус|focus|switch|show|go|activate|raise|bring|open|открой\w*)\b", _I),
}
_INTENT = {"minimize": "window.minimize", "maximize": "window.maximize", "restore": "window.restore",
           "close": "window.close", "focus": "window.switch"}
_WINDOW_NOUN = re.compile(r"\b(?:окн\w+|window)\b(?!\s+(?:terminal|powershell|explorer|media|defender|security|update|store))", _I)
_HIDE_NEEDS_PLACE = re.compile(r"^(?:спрячь|скрой|убери)\b", _I)
_PLACE = re.compile(r"\b(?:в\s+(?:панель\s+задач|трей)|to\s+(?:the\s+)?(?:tray|taskbar))\b", _I)
_FOREGROUND = re.compile(r"\b(?:на\s+передний\s+план|to\s+(?:the\s+)?(?:front|foreground)|in\s+front)\b", _I)
_SCOPE_ALL = re.compile(r"^(?:все|всё|all|everything)\b|\b(?:все|всё|all)\s+(?:окна|windows)\b", _I)
_NOT_WINDOW_OBJECT = slots.NOT_WINDOW_OBJECT
_NEED = re.compile(
    r"^(?:(?:мне\s+)?(?:нужен|нужна|нужно|нужны|надо|понадобится)|(?:i\s+)?(?:need|want)(?:\s+to\s+use)?|дай\s+(?:мне\s+)?|"
    r"хочу\s+(?:использовать\s+)?)\s+", _I)
_NEED_NOT_APP = re.compile(r"\b(?:помощ\w*|help|совет\w*|advice|денег|money|время|time|отдых\w*|break|сайт\w*|site)\b", _I)
_LIST = re.compile(
    r"^(?:какие\s+(?:у\s+меня\s+)?(?:окна|приложения)\s+(?:сейчас\s+)?открыты|список\s+(?:открытых\s+)?окон|"
    r"покажи\s+(?:список\s+(?:открытых\s+)?окон|(?:открытые\s+)?окна)|"
    r"what\s+windows\s+are\s+open|list\s+(?:the\s+)?(?:open\s+)?windows|"
    r"show\s+(?:me\s+)?(?:the\s+)?(?:open\s+)?windows)$", _I)


def _is_known_app(app: str) -> bool:
    return app in slots.APPS


def parse_window_command(text: str, lang: str) -> Intent | None:
    t = re.sub(r"[,;]+", " ", text.strip().strip(" .!?,;:\"'«»"))
    t = re.sub(r"\b(?:пожалуйста|плиз|please)\b", " ", t, flags=_I)
    t = _POLITE.sub("", " ".join(t.split())).strip()
    t = _TAIL.sub("", t).strip()
    if not t:
        return None
    if _LIST.match(t):
        return Intent("window.list", {}, 1.0, lang, text)
    need = _NEED.match(t)
    if need:                                                       # «мне нужен Steam»
        target = t[need.end():].strip(" .!?,")
        app = slots.resolve_app(target)
        if target and not _NEED_NOT_APP.search(target) and _is_known_app(app):
            return Intent("app.open", {"app": app}, 0.95, lang, text)
        return None
    action = next((a for a, rx in _VERBS.items() if rx.match(t)), None)
    if action is None:
        return None
    verb = _VERBS[action].match(t)
    assert verb is not None
    rest = t[verb.end():].strip()
    has_noun = bool(_WINDOW_NOUN.search(rest))
    probe = _FOREGROUND.sub(" ", _PLACE.sub(" ", rest))
    if _SCOPE_ALL.search(probe) or _NOT_WINDOW_OBJECT.search(probe):
        return None
    if _HIDE_NEEDS_PLACE.match(t) and not (_PLACE.search(rest) or has_noun):
        return None
    if action == "focus" and verb.group(0).lower().startswith(("open", "открой")) and not has_noun:
        return None                                               # «открой X» — запуск, это app.open
    if action == "focus" and verb.group(0).lower().startswith("bring") and not (has_noun or _FOREGROUND.search(rest)):
        return None                                               # «bring up X» оставляем запуску
    if action == "close" and not has_noun:
        return None                                               # «закрой Discord» — прежний app.close
    got = slots._window_target(f"{verb.group(0)} {rest}")
    app = got.get("app")
    if not app:
        return None
    if action == "close" and app == "browser":
        return None                                               # прежний browser.close_window / поведение Core
    if not has_noun and not _is_known_app(app) and action in ("restore", "focus"):
        return None
    if not has_noun and not _is_known_app(app) and action in ("minimize", "maximize") and len(str(app).split()) > 3:
        return None
    return Intent(_INTENT[action], {"app": app}, 0.95, lang, text)
