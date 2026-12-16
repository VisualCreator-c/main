"""Отдельный чат Jarvis Core для команд управления компьютером."""
from __future__ import annotations

import logging
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from jarvisai.agent.nlu.local_commands import protected_command_text
from jarvisai.ui import theme
from jarvisai.ui.icons import make_icon
from jarvisai.ui.pages.chat_page import ComposerEdit
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import style_send_button, ui_font

log = logging.getLogger(__name__)


class JarvisChatPage(QWidget):
    """Чат с детерминированным Jarvis Core. Не использует локальную LLM."""

    command_requested = Signal(str)
    stop_requested = Signal()
    clear_history_requested = Signal()

    QUICK_COMMANDS = (
        ("jarvis_chat.quick.open_browser", "Открой браузер"),
        ("jarvis_chat.quick.minimize", "Сверни все окна"),
        ("jarvis_chat.quick.power", "Выключи компьютер"),
    )

    def __init__(self, tr: QtTranslator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._history = None
        self._messages: list[dict[str, str]] = []
        self._busy = False
        self._command_available = False
        self._voice_response_active = False
        self._stopping = False

        root = QVBoxLayout(self)
        self._root = root
        self._compact = False
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # Hero header — visually identifies this as the computer-control channel.
        hero = QFrame(self)
        hero.setObjectName("jarvisChatHero")
        hero.setStyleSheet("QFrame#jarvisChatHero { background: transparent; border: none; }")
        self._hero_layout = hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(18, 14, 18, 14)
        hero_layout.setSpacing(14)
        self._mark = QLabel("◈")
        self._mark.setFixedSize(50, 50)
        self._mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._mark.setFont(ui_font(28, bold=True))
        self._mark.setStyleSheet(
            f"color: {theme.text_color(theme.CYAN_LIGHT)};"
            f" background: {theme.css_rgba(theme.BLUE, 0.30)};"
            f" border: 1px solid {theme.css_rgba(theme.EDGE, 0.45)}; border-radius: 15px;"
        )
        self._mark.hide()
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        self._title = QLabel()
        self._title.setFont(ui_font(25, bold=True))
        self._subtitle = QLabel()
        self._subtitle.setWordWrap(True)
        self._subtitle.setStyleSheet(f"color: {theme.text_color(theme.MUTED)}; border: none;")
        title_col.addWidget(self._title)
        title_col.addWidget(self._subtitle)
        hero_layout.addLayout(title_col, 1)
        self._core_status = QLabel()
        self._core_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._core_status.setStyleSheet(
            f"color: {theme.text_color(theme.CYAN_LIGHT)};"
            " background: transparent; border: none; padding: 7px 11px;"
        )
        hero_layout.addWidget(self._core_status, 0, Qt.AlignmentFlag.AlignVCenter)
        self._clear_button = QPushButton()
        self._clear_button.clicked.connect(self.clear_history_requested.emit)
        self._clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        hero_layout.addWidget(self._clear_button, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(hero)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(8)
        self._quick_buttons: list[tuple[QPushButton, str]] = []
        for key, command in self.QUICK_COMMANDS:
            button = QPushButton()
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setStyleSheet(
                f"QPushButton {{ color: {theme.text_color(theme.CYAN_LIGHT)};"
                f" background: palette(midlight);"
                f" border: 1px solid {theme.css_rgba(theme.EDGE, 0.40)}; border-radius: 12px; padding: 8px 13px; }}"
                f"QPushButton:hover {{ background: {theme.css_rgba(theme.BLUE, 0.30)};"
                f" border: 1px solid {theme.css_rgba(theme.CYAN, 0.75)}; }}"
            )
            button.clicked.connect(lambda checked=False, value=command: self._send_text(value))
            self._quick_buttons.append((button, key))
            quick_row.addWidget(button)
        quick_row.addStretch(1)
        root.addLayout(quick_row)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setStyleSheet(
            f"QScrollArea {{ background: palette(light);"
            f" border: 1px solid {theme.css_rgba(theme.CYAN, 0.16)}; border-radius: 16px; }}"
        )
        self._transcript = QWidget()
        self._messages_layout = QVBoxLayout(self._transcript)
        self._messages_layout.setContentsMargins(14, 14, 14, 14)
        self._messages_layout.setSpacing(16)
        self._welcome = QFrame(self._transcript)
        self._welcome.setObjectName("commandWelcome")
        self._welcome.setStyleSheet(
            f"QFrame#commandWelcome {{ background: palette(midlight);"
            f" border: 1px solid {theme.css_rgba(theme.EDGE, 0.4)}; border-radius: 16px; }}"
        )
        welcome_layout = QVBoxLayout(self._welcome)
        welcome_layout.setContentsMargins(22, 20, 22, 20)
        welcome_layout.setSpacing(8)
        self._welcome_title = QLabel()
        self._welcome_title.setFont(ui_font(20, bold=True))
        self._welcome_text = QLabel()
        self._welcome_text.setWordWrap(True)
        self._welcome_text.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)}; border: none;")
        welcome_layout.addWidget(self._welcome_title)
        welcome_layout.addWidget(self._welcome_text)
        self._messages_layout.addWidget(self._welcome)
        self._messages_layout.addStretch(1)
        self._scroll.setWidget(self._transcript)
        self._transcript.setAutoFillBackground(False)
        self._scroll.viewport().setAutoFillBackground(False)
        self._transcript.setAutoFillBackground(False)
        self._scroll.viewport().setAutoFillBackground(False)
        root.addWidget(self._scroll, 1)

        composer = QFrame(self)
        composer.setObjectName("jarvisComposer")
        composer.setStyleSheet(
            f"QFrame#jarvisComposer {{ background: palette(midlight);"
            f" border: 1px solid {theme.css_rgba(theme.EDGE, 0.58)}; border-radius: 16px; }}"
        )
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(12, 9, 10, 9)
        composer_layout.setSpacing(10)
        self._input = ComposerEdit()
        self._input.submit_requested.connect(self._send_editor)
        self._input.setFixedHeight(72)
        self._input.setTabChangesFocus(True)
        self._input.setStyleSheet(
            f"QPlainTextEdit {{ background: transparent; border: none;"
            f" color: {theme.text_color(theme.WHITE)}; padding: 4px; }}"
        )
        composer_layout.addWidget(self._input, 1)
        self._send_button = QPushButton()
        style_send_button(self._send_button)
        self._send_icon = self._send_button.icon()
        self._stop_icon = make_icon("stop", QColor(*theme.CYAN_LIGHT), 18)
        self._send_button.setMinimumWidth(118)
        self._send_button.setMinimumHeight(46)
        self._send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_button.clicked.connect(self._send_or_stop)
        composer_layout.addWidget(self._send_button, 0, Qt.AlignmentFlag.AlignBottom)
        root.addWidget(composer)

        self._footer = QLabel()
        self._footer.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
        root.addWidget(self._footer)
        self.retranslate()
        self._set_busy(False)

    def set_compact(self, compact: bool) -> None:
        """Рядом с голосовой колонкой: тот же чат, но шапка ниже (без значка и длинного описания)."""
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        self._mark.hide()
        self._subtitle.setVisible(not compact)
        self._title.setFont(ui_font(20 if compact else 25, bold=True))
        self._root.setContentsMargins(*((4, 6, 4, 10) if compact else (20, 18, 20, 18)))
        self._hero_layout.setContentsMargins(*((16, 10, 12, 10) if compact else (18, 14, 18, 14)))
        self._root.setSpacing(10 if compact else 12)

    @property
    def message_count(self) -> int:
        return len(self._messages)

    def focus_input(self) -> None:
        self._input.setFocus()

    def scroll_position(self) -> int:
        """Позиция просмотра для сохранения при сворачивании правой панели."""
        return self._scroll.verticalScrollBar().value()

    def restore_scroll_position(self, value: int) -> None:
        """Возвращает позицию после завершения Qt-перекомпоновки панели."""
        self._scroll.verticalScrollBar().setValue(max(0, int(value)))

    def retranslate(self) -> None:
        self._title.setText(self._tr.t("jarvis_chat.title"))
        self._subtitle.setText(self._tr.t("jarvis_chat.subtitle"))
        self._core_status.setText(self._tr.t("jarvis_chat.core_badge"))
        self._clear_button.setText(self._tr.t("chat.clear"))
        self._welcome_title.setText(self._tr.t("jarvis_chat.welcome_title"))
        self._welcome_text.setText(self._tr.t("jarvis_chat.welcome_text"))
        for button, key in self._quick_buttons:
            button.setText(self._tr.t(key))
        self._input.setPlaceholderText(self._tr.t("jarvis_chat.input.placeholder"))
        self._send_button.setText(self._tr.t("jarvis_chat.send"))
        self._footer.setText(self._tr.t("jarvis_chat.footer").format(count=len(self._messages)))
        self._set_command_available(self._command_available)

    def set_history_store(self, history) -> None:
        self._history = history
        if history is not None:
            self.load_history(history.recent_jarvis_chat_messages(100))

    def load_history(self, rows: list[dict]) -> None:
        self.clear_messages()
        for item in rows:
            role, text = str(item.get("role", "")), str(item.get("text", ""))
            if role in {"user", "assistant"}:
                self._append_message(role, text, persist=False)

    def set_command_available(self, enabled: bool) -> None:
        self._command_available = bool(enabled)
        self._set_command_available(self._command_available)

    def _set_command_available(self, enabled: bool) -> None:
        active = self._busy or self._voice_response_active
        key = "chat.stopping" if self._stopping else "chat.stop" if active else "jarvis_chat.send"
        self._send_button.setText(self._tr.t(key))
        self._send_button.setIcon(self._stop_icon if active else self._send_icon)
        self._send_button.setEnabled(active and not self._stopping or bool(enabled) and not active)
        for button, _key in self._quick_buttons:
            button.setEnabled(bool(enabled) and not self._busy)
        if not enabled:
            self._core_status.setText(self._tr.t("jarvis_chat.core_offline"))
        else:
            self._core_status.setText(self._tr.t("jarvis_chat.core_badge"))

    def set_voice_response_active(self, active: bool) -> None:
        self._voice_response_active = active
        if not active and not self._busy:
            self._stopping = False
        self._set_command_available(self._command_available)

    def _send_or_stop(self) -> None:
        if self._busy or self._voice_response_active:
            self._stopping = True
            self._set_command_available(self._command_available)
            self.stop_requested.emit()
        else:
            self._send_editor()

    def _send_editor(self) -> None:
        self._send_text(self._input.toPlainText())

    def _send_text(self, value: str) -> None:
        text = str(value or "").lstrip()
        if not text.strip() or self._busy:
            return
        if not self._command_available:
            self._append_message("assistant", self._tr.t("chat.command_unavailable"))
            return
        visible = protected_command_text(text)
        self._append_message("user", visible.strip())
        if visible == text:
            text = text.strip()
        self._input.clear()
        self._set_busy(True)
        self.command_requested.emit(text)

    def append_command_reply(self, text: str, *, notification: bool = False) -> None:
        self._append_message("assistant", text)
        if not notification:
            self._set_busy(False)

    def append_private_preview(self, text: str) -> None:
        self._append_message("assistant", text[:2000], persist=False)

    def clear_messages(self) -> None:
        self._messages.clear()
        while self._messages_layout.count():
            item = self._messages_layout.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not self._welcome:
                widget.hide()
                widget.deleteLater()
        self._welcome.show()
        self._messages_layout.addWidget(self._welcome)
        self._messages_layout.addStretch(1)
        self._update_footer()

    def _append_message(self, role: str, text: str, *, persist: bool = True) -> None:
        role = "user" if role == "user" else "assistant"
        text = str(text)[:100_000]
        self._messages.append({"role": role, "content": text})
        self._welcome.hide()

        row = QWidget(self._transcript)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)
        bubble = QFrame(row)
        bubble.setObjectName("commandBubble")
        bubble.setMaximumWidth(760)
        if role == "user":
            bg = "palette(shadow)"
            border = theme.css_rgba(theme.CYAN, 0.48)
        else:
            bg = "palette(midlight)"
            border = theme.css_rgba(theme.CYAN, 0.22)
        bubble.setStyleSheet(
            f"QFrame#commandBubble {{ background: {bg}; border: 1px solid {border}; border-radius: 15px; }}"
        )
        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(14, 10, 14, 11)
        bubble_layout.setSpacing(5)
        author = QLabel(self._tr.t("chat.you") if role == "user" else self._tr.t("jarvis_chat.assistant"))
        author.setFont(ui_font(12, bold=True))
        author.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)}; border: none;")
        body = QLabel(text)
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.PlainText)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet(f"color: {theme.text_color(theme.WHITE)}; border: none; padding: 1px;")
        bubble_layout.addWidget(author)
        bubble_layout.addWidget(body)
        if role == "user":
            row_layout.addStretch(1)
            row_layout.addWidget(bubble, 5)
        else:
            row_layout.addWidget(bubble, 5)
            row_layout.addStretch(1)
        self._messages_layout.insertWidget(max(1, self._messages_layout.count() - 1), row)

        if persist and self._history is not None:
            try:
                self._history.add_jarvis_chat_message(role, text)
            except Exception:
                log.exception("could not persist Jarvis Core chat message")
        self._update_footer()
        QTimer.singleShot(0, lambda: self._scroll.verticalScrollBar().setValue(
            self._scroll.verticalScrollBar().maximum()))

    def _update_footer(self) -> None:
        self._footer.setText(self._tr.t("jarvis_chat.footer").format(count=len(self._messages)))

    def _set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if not busy:
            self._stopping = False
        self._input.setEnabled(not busy)
        self._clear_button.setEnabled(not busy)
        self._set_command_available(self._command_available)

