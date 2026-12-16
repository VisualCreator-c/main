"""Вкладка «Общение с ИИ»: до этапа 6 честно сообщает, что функция ещё не реализована."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from jarvisai.ui import theme
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import ui_font


class ChatPlaceholder(QWidget):
    clear_history_requested = Signal()

    def __init__(self, tr: QtTranslator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._title = QLabel()
        self._title.setFont(ui_font(30, bold=True))
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._body = QLabel()
        self._body.setFont(ui_font(15))
        self._body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._body.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
        self._history = QLabel()
        self._history.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._history.setWordWrap(True)
        self._history.setFont(ui_font(12))
        self._history.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
        self._history_count = 0
        self._clear_button = QPushButton()
        self._clear_button.setObjectName("primary")
        self._clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear_button.clicked.connect(self.clear_history_requested.emit)
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        lay.addWidget(self._title)
        lay.addSpacing(12)
        lay.addWidget(self._body)
        lay.addSpacing(18)
        lay.addWidget(self._history)
        lay.addWidget(self._clear_button, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(2)
        self.retranslate()

    def set_history_count(self, count: int) -> None:
        self._history_count = max(0, int(count))
        self._update_history_text()

    def _update_history_text(self) -> None:
        self._history.setText(self._tr.t("chat.history.status").format(count=self._history_count))

    def retranslate(self) -> None:
        self._title.setText(self._tr.t("chat.placeholder.title"))
        self._body.setText(self._tr.t("chat.placeholder.body"))
        self._clear_button.setText(self._tr.t("chat.history.clear"))
        self._update_history_text()
