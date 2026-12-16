"""Spelling underlines in chat drafts, using the installed Windows dictionaries."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from weakref import ref

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QTextEdit

from jarvisai.chat.code_recognition.prose import is_codey
from jarvisai.ui.windows_spelling import windows_misspellings

_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="chat-spelling")
_WORD = re.compile(r"[A-Za-zА-Яа-яЁё]+(?:['’-][A-Za-zА-Яа-яЁё]+)*")
_CYRILLIC = re.compile(r"[А-Яа-яЁё]")
_LATIN = re.compile(r"[A-Za-z]")
_FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
_SKIP = re.compile(r"`[^`\n]*`|(?:https?://|www\.|[A-Za-z]:[\\/])\S+|\b[\w.+-]+@\w[\w.-]*\.[A-Za-z]{2,}|"
                   r"(?<!\w)(?:\.?\w+[\\/])+[\w.\-]+|\b[\w-]+\.(?:py|zip|txt|md|exe|json|ps1|js|gguf)\b", re.I)
_APP_WORDS = frozenset({"jarvis", "jarvisai", "джарвис", "джарвиса", "джарвису", "windows", "yandex", "chrome",
                       "python", "powershell", "github", "ии", "нейроголос", "нейроголоса", "нейроголосом"})
_KNOWN_TYPOS = frozenset({"прочитанно", "сдесь", "здраствуйте", "пожалуста", "извените"})
_LIMIT = 16_000


def _word_ranges(text: str) -> dict[str, dict[str, list[tuple[int, int]]]]:
    words: dict[str, dict[str, list[tuple[int, int]]]] = {"ru": {}, "en": {}}
    offset = 0
    fence = ""
    for line in text[:_LIMIT].splitlines(keepends=True):
        match = _FENCE.match(line)
        if match and not fence:
            fence = match[1]
        elif match and fence and match[1].startswith(fence) and not match[2].strip():
            fence = ""
        elif not fence and not is_codey(line):
            masked = _SKIP.sub(lambda found: " " * len(found[0]), line)
            for word in _WORD.finditer(masked):
                value = word[0].casefold()
                if len(value) < 2 or len(value) > 48 or value in _APP_WORDS:
                    continue
                start, end = word.span()
                adjacent = masked[max(0, start-1):start] + masked[end:end+1]
                if any(char.isdigit() or char == "_" for char in adjacent):
                    continue
                cyr, latin = _CYRILLIC.search(value), _LATIN.search(value)
                if cyr and latin:
                    continue
                words["ru" if cyr else "en"].setdefault(value, []).append((offset + start, offset + end))
        offset += len(line)
    return words


def spelling_ranges(text: str) -> list[tuple[int, int]]:
    words = _word_ranges(text)
    invalid = windows_misspellings({lang: tuple(group) for lang, group in words.items() if group})
    ranges = [span for group in words.values() for word, spans in group.items()
              if word in invalid or word in _KNOWN_TYPOS for span in spans]
    # QTextCursor addresses UTF-16 units, including the second unit of emoji.
    positions = [0]
    for char in text[:_LIMIT]:
        positions.append(positions[-1] + (2 if ord(char) > 0xffff else 1))
    return sorted((positions[start], positions[end]) for start, end in ranges)


class SpellingOverlay(QObject):
    result = Signal(int, object)

    def __init__(self, editor) -> None:
        super().__init__(editor)
        self._editor = editor
        self._revision = 0
        self._pending = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(240)
        self._timer.timeout.connect(self._check)
        self.result.connect(self._show, Qt.ConnectionType.QueuedConnection)
        editor.textChanged.connect(self._changed)

    def _changed(self) -> None:
        self._revision += 1
        self._editor.setExtraSelections([])
        self._timer.start()

    def _check(self) -> None:
        if self._pending:
            return
        text = self._editor.toPlainText()[:_LIMIT]
        if not text.strip():
            return
        self._pending = True
        owner, revision = ref(self), self._revision

        def deliver(future) -> None:
            overlay = owner()
            if overlay is not None:
                try:
                    overlay.result.emit(revision, future.result() if not future.exception() else [])
                except RuntimeError:  # editor was closed while the system spell checker was running
                    return

        _POOL.submit(spelling_ranges, text).add_done_callback(deliver)

    @Slot(int, object)
    def _show(self, revision: int, spans: list[tuple[int, int]]) -> None:
        self._pending = False
        if revision != self._revision:
            self._timer.start()
            return
        styling = QTextCharFormat()
        styling.setUnderlineColor(QColor("#ef5261"))
        styling.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
        highlights = []
        for start, end in spans:
            item = QTextEdit.ExtraSelection()
            item.format = styling
            item.cursor = QTextCursor(self._editor.document())
            item.cursor.setPosition(start)
            item.cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            highlights.append(item)
        self._editor.setExtraSelections(highlights)
