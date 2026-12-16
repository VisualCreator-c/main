"""Inline execution card for the AI chat (Stage 6.4C).

Shows language, runtime, syntax result, code preview, status and results. It has NO run / approve /
reject button: the only way to confirm or refuse a run is a normal message sent with the Send button.
The only control is a passive "copy code" button.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from jarvisai.chat.code_flow.cards import ExecutionCard
from jarvisai.chat.code_flow.view import CardView, build_view
from jarvisai.ui import theme
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import ui_font

OK = (88, 224, 166)
MUTED = (140, 170, 205)
_TONES = {"info": theme.CYAN, "accent": theme.BLUE_BRIGHT, "ok": OK, "warn": theme.GOLD, "error": theme.ALERT,
          "muted": MUTED}
MONO_FAMILIES = ["Cascadia Mono", "Consolas", "Courier New", "monospace"]


def mono_font(px: int = 13) -> QFont:
    f = QFont()
    f.setFamilies(MONO_FAMILIES)
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setPointSizeF(px * 0.75)
    return f


class MonoView(QPlainTextEdit):
    """Read-only, selectable monospace text that never grows beyond ``max_lines`` (it scrolls instead)."""

    def __init__(self, parent: QWidget | None = None, *, max_lines: int = 14,
                 color: tuple[int, int, int] = theme.WHITE) -> None:
        super().__init__(parent)
        self._max_lines = max_lines
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFont(mono_font(13))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setStyleSheet(
            f"QPlainTextEdit {{ background: palette(light);"
            f" color: {theme.text_color(color)}; border: 1px solid {theme.css_rgba(theme.CYAN, 0.16)};"
            " border-radius: 8px; padding: 4px; }")

    def set_code(self, text: str) -> None:
        self.setPlainText(text)
        lines = max(1, min(self._max_lines, text.count("\n") + 1))
        self.setFixedHeight(int(lines * self.fontMetrics().lineSpacing() + 22))


class ExecutionCardWidget(QFrame):
    """One card. ``update_card`` re-renders it from the (Qt-free) ``CardView`` view model."""

    def __init__(self, tr: QtTranslator, card: ExecutionCard, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._card = card
        self._code = card.code
        self.setObjectName("execCard")
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(8)
        self._lang = QLabel()
        self._lang.setFont(ui_font(12, bold=True))
        self._source = QLabel()
        self._state = QLabel()
        self._state.setFont(ui_font(12, bold=True))
        head.addWidget(self._lang)
        head.addWidget(self._source)
        head.addStretch(1)
        head.addWidget(self._state)
        root.addLayout(head)

        self._meta = QLabel()
        self._meta.setWordWrap(True)
        root.addWidget(self._meta)

        self._code_view = MonoView(self, max_lines=12)
        root.addWidget(self._code_view)
        self._more = QLabel()
        root.addWidget(self._more)

        self._note = QLabel()
        self._note.setWordWrap(True)
        root.addWidget(self._note)

        self._out_title = QLabel()
        self._out_title.setFont(ui_font(11, bold=True))
        self._out_view = MonoView(self, max_lines=10)
        self._err_title = QLabel()
        self._err_title.setFont(ui_font(11, bold=True))
        self._err_view = MonoView(self, max_lines=8, color=theme.ALERT)
        for widget in (self._out_title, self._out_view, self._err_title, self._err_view):
            root.addWidget(widget)

        foot = QHBoxLayout()
        self._result_meta = QLabel()
        self._truncated = QLabel()
        self._copy = QPushButton()
        self._copy.setObjectName("codeCopy")
        self._copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self._copy.clicked.connect(self._copy_code)
        foot.addWidget(self._result_meta)
        foot.addWidget(self._truncated)
        foot.addStretch(1)
        foot.addWidget(self._copy)
        root.addLayout(foot)
        self.update_card(card)

    @property
    def card_id(self) -> str:
        return self._card.card_id

    def update_card(self, card: ExecutionCard) -> None:
        self._card = card
        self._code = card.code
        v: CardView = build_view(card, self._tr.t)
        self.view = v
        color = _TONES.get(v.tone, theme.CYAN)
        self.setStyleSheet(
            f"QFrame#execCard {{ background: palette(midlight);"
            f" border: 1px solid {theme.css_rgba(color, 0.55)}; border-left: 4px solid {theme.css_rgba(color, 0.95)};"
            " border-radius: 12px; }")
        dim = f"color: {theme.text_color(theme.CYAN_LIGHT)}; border: none;"
        self._lang.setText(v.language_label)
        self._lang.setStyleSheet(f"color: {theme.text_color(theme.WHITE)}; background: {theme.css_rgba(theme.BLUE, 0.30)};"
                                 " border: none; border-radius: 7px; padding: 2px 8px;")
        self._source.setText(v.source_label)
        self._source.setStyleSheet(dim)
        self._state.setText(v.state_label)
        self._state.setStyleSheet(f"color: {theme.text_color(color)}; border: none;")
        self._meta.setText(f"{self._tr.t('card.runtime')}: {v.runtime_text}   ·   {self._tr.t('card.syntax')}: {v.syntax_text}")
        self._meta.setStyleSheet(dim)
        self._code_view.set_code(v.code_preview)
        self._code_view.setVisible(bool(v.code_preview))
        self._more.setText(v.code_hidden)
        self._more.setVisible(bool(v.code_hidden))
        self._more.setStyleSheet(dim)
        self._note.setText(v.note)
        self._note.setVisible(bool(v.note))
        self._note.setStyleSheet(f"color: {theme.text_color(color)}; border: none;")
        self._out_title.setText(self._tr.t("card.stdout"))
        self._out_title.setStyleSheet(dim)
        show_out = bool(v.show_output and v.stdout)
        self._out_title.setVisible(show_out)
        self._out_view.setVisible(show_out)
        if show_out:
            self._out_view.set_code(v.stdout)
        self._err_title.setText(self._tr.t("card.stderr"))
        self._err_title.setStyleSheet(f"color: {theme.text_color(theme.ALERT)}; border: none;")
        self._err_title.setVisible(v.show_stderr)
        self._err_view.setVisible(v.show_stderr)
        if v.show_stderr:
            self._err_view.set_code(v.stderr)
        self._result_meta.setText(v.meta_text)
        self._result_meta.setVisible(bool(v.meta_text))
        self._result_meta.setStyleSheet(dim)
        self._truncated.setText(v.truncated_note)
        self._truncated.setVisible(bool(v.truncated_note))
        self._truncated.setStyleSheet(f"color: {theme.text_color(theme.GOLD)}; border: none;")
        self._copy.setText(self._tr.t("card.copy"))
        self._copy.setVisible(v.can_copy)
        self._copy.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {theme.text_color(theme.CYAN_LIGHT)};"
            f" border: 1px solid {theme.css_rgba(theme.CYAN, 0.30)}; border-radius: 8px; padding: 3px 10px; }}"
            f"QPushButton:hover {{ background: {theme.css_rgba(theme.BLUE, 0.25)}; }}")

    def retranslate(self) -> None:
        self.update_card(self._card)

    def _copy_code(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._code)
        self._copy.setText(self._tr.t("card.copied"))
        QTimer.singleShot(1400, self._restore_copy_label)

    def _restore_copy_label(self) -> None:
        try:                                   # the card may have been deleted in the meantime
            self._copy.setText(self._tr.t("card.copy"))
        except RuntimeError:
            pass
