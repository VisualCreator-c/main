"""Qt-обёртка над Translator: сигнал `changed` для живой смены языка."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from jarvisai.i18n.strings import Translator


class QtTranslator(QObject):
    changed = Signal()

    def __init__(self, lang: str = "ru") -> None:
        super().__init__()
        self._tr = Translator(lang)

    @property
    def lang(self) -> str:
        return self._tr.lang

    def t(self, key: str) -> str:
        return self._tr.t(key)

    def set_language(self, lang: str) -> None:
        if lang != self._tr.lang:
            self._tr.set_language(lang)
            self.changed.emit()
