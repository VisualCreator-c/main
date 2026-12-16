"""Диалоги. Окно Pro — информационное: покупки и активации лицензии пока нет, и это сказано прямо."""
from __future__ import annotations

from datetime import datetime
import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from jarvisai.ui import theme
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import ui_font


class ProDialog(QDialog):
    def __init__(self, tr: QtTranslator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        t = tr.t
        self.setWindowTitle(t("pro.dialog.title"))
        self.setModal(True)
        self.setMinimumWidth(460)
        title = QLabel(t("pro.title"))
        title.setFont(ui_font(22, bold=True))
        title.setStyleSheet(f"color: {theme.text_color(theme.GOLD)};")
        body = QLabel(t("pro.dialog.body"))
        body.setWordWrap(True)
        body.setFont(ui_font(14))
        note = QLabel(t("pro.dialog.unavailable"))
        note.setWordWrap(True)
        note.setFont(ui_font(13))
        note.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
        close = QPushButton(t("common.close"))
        close.setObjectName("primary")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 22)
        lay.setSpacing(14)
        lay.addWidget(title)
        lay.addWidget(body)
        lay.addWidget(note)
        lay.addLayout(row)


def format_action(row: dict, tr: QtTranslator) -> str:
    """Одна строка журнала: время · инструмент · результат."""
    when = datetime.fromtimestamp(float(row.get("ts") or 0)).strftime("%d.%m %H:%M:%S")
    status = tr.t("log.ok") if row.get("ok") else tr.t("log.fail")
    text = f"{when}  {row.get('tool', '?')}  [{status}]"
    msg = (row.get("message") or "").strip()
    return f"{text}  {msg}" if msg else text


class ActionLogDialog(QDialog):
    """Search and clear the saved actions from a single dialog."""

    def __init__(self, tr: QtTranslator, rows: list[dict], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._rows = rows
        self._clear_callback = None
        t = tr.t
        self.setWindowTitle(t("log.title"))
        self.setModal(True)
        self.resize(840, 500)
        self.setMinimumSize(580, 360)
        self._search = QLineEdit()
        self._search.setPlaceholderText(t("log.search"))
        self._search.textChanged.connect(self._populate)
        self._summary = QLabel()
        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels([t(f"log.column.{key}") for key in
                                               ("time", "tool", "status", "details")])
        self._table.verticalHeader().hide()
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._table.setStyleSheet(
            f"QTableWidget {{ background: palette(midlight);"
            f" gridline-color: {theme.text_color(theme.CYAN)}; }}"
            f" QHeaderView::section {{ background: palette(midlight);"
            f" color: {theme.text_color(theme.CYAN_LIGHT)}; padding: 8px; }}")
        self._clear = QPushButton(t("log.clear"))
        self._clear.clicked.connect(self._clear_log)
        close = QPushButton(t("common.close"))
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        actions = QHBoxLayout()
        actions.addWidget(self._clear)
        actions.addStretch(1)
        actions.addWidget(close)
        self._body = QWidget(self)
        self._root = QVBoxLayout(self)
        self._root.addWidget(self._body)
        layout = QVBoxLayout(self._body)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)
        layout.addWidget(self._search)
        layout.addWidget(self._summary)
        layout.addWidget(self._table, 1)
        layout.addLayout(actions)
        self._populate()

    def set_workflow_history(self, panel: QWidget, styles: str) -> None:
        from PySide6.QtWidgets import QTabWidget
        self.setObjectName("macrosPage")
        self.setStyleSheet(styles + "#macrosPage { background: palette(window); }")
        self._root.removeWidget(self._body)
        tabs = QTabWidget(self)
        tabs.addTab(self._body, self._tr.t("log.commands_tab"))
        tabs.addTab(panel, self._tr.t("log.automation_tab"))
        self._root.addWidget(tabs)

    def set_clear_callback(self, callback) -> None:
        self._clear_callback = callback
        self._populate()

    def _populate(self, query: str = "") -> None:
        t = self._tr.t
        query = self._search.text().strip().casefold()
        rows = [row for row in self._rows if query in format_action(row, self._tr).casefold()]
        self._table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            values = (
                datetime.fromtimestamp(float(row.get("ts") or 0)).strftime("%d.%m %H:%M:%S"),
                str(row.get("tool", "?")),
                t("log.ok" if row.get("ok") else "log.fail"),
                str(row.get("message") or row.get("error_code") or ""),
            )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value)
                self._table.setItem(index, column, item)
        self._table.resizeRowsToContents()
        self._summary.setText(t("log.count").format(shown=len(rows), total=len(self._rows))
                              if rows else t("log.no_matches" if self._rows else "log.empty"))
        self._clear.setEnabled(bool(self._clear_callback and self._rows))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._table.resizeRowsToContents()

    def _clear_log(self) -> None:
        if self._clear_callback is None:
            return
        t = self._tr.t
        buttons = QMessageBox.StandardButton
        if QMessageBox.question(self, t("log.clear"), t("log.clear_confirm"),
                                buttons.Yes | buttons.No, buttons.No) != buttons.Yes:
            return
        try:
            self._clear_callback()
        except Exception:
            logging.getLogger(__name__).exception("could not clear action log")
            QMessageBox.warning(self, t("log.clear"), t("log.clear_failed"))
            return
        self._rows = []
        self._populate()


class ConfirmDialog(QDialog):
    """Подтверждение действия кнопкой. Немодальное: голосовой ответ («да»/«нет») может закрыть его раньше.
    `answered(bool)` — решение принято кнопкой (канал UI; только так подтверждаются STRICT-действия)."""

    answered = Signal(bool)

    def __init__(self, tr: QtTranslator, description: str, strict: bool, voice_possible: bool,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr.t("confirm.title"))
        self.setModal(False)
        self.setMinimumWidth(420)
        self._done = False
        title = QLabel(tr.t("confirm.title"))
        title.setFont(ui_font(20, bold=True))
        title.setStyleSheet(f"color: {theme.text_color(theme.GOLD if strict else theme.CYAN)};")
        body = QLabel(description)
        body.setTextFormat(Qt.TextFormat.PlainText)
        body.setWordWrap(True)
        body.setFont(ui_font(15))
        hint = QLabel(tr.t("confirm.voice_hint") if voice_possible else tr.t("confirm.strict_hint"))
        hint.setWordWrap(True)
        hint.setFont(ui_font(13))
        hint.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
        yes = QPushButton(tr.t("confirm.yes"))
        yes.setObjectName("primary")
        yes.setCursor(Qt.CursorShape.PointingHandCursor)
        no = QPushButton(tr.t("confirm.no"))
        no.setCursor(Qt.CursorShape.PointingHandCursor)
        yes.clicked.connect(lambda: self._finish(True))
        no.clicked.connect(lambda: self._finish(False))
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(no)
        row.addWidget(yes)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 22)
        lay.setSpacing(14)
        lay.addWidget(title)
        if len(description) > 360 or description.count("\n") > 5:
            plan = QScrollArea()
            plan.setFrameShape(QFrame.Shape.NoFrame)
            plan.setWidgetResizable(True)
            plan.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            plan.setMaximumHeight(320)
            plan.setWidget(body)
            lay.addWidget(plan)
        else:
            lay.addWidget(body)
        lay.addWidget(hint)
        lay.addLayout(row)

    def _finish(self, accepted: bool) -> None:
        if not self._done:
            self._done = True
            self.answered.emit(accepted)
        self.close()

    def close_silently(self) -> None:
        """Закрыть без решения (подтверждение пришло голосом, истекло время)."""
        self._done = True
        self.close()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._done:                            # закрыли крестиком = отказ
            self._done = True
            self.answered.emit(False)
        super().closeEvent(event)
