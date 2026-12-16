"""Macro editor, explicit preference memory and run journal."""
from __future__ import annotations

import logging
from PySide6.QtCore import Signal, QSize, QTimer, Qt
from PySide6.QtGui import QColor, QKeySequence, QTextCursor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QLineEdit,
    QPlainTextEdit, QListWidget, QFrame, QSizePolicy,
    QStyledItemDelegate, QStyleOptionViewItem, QStyle, QTableWidget, QTableWidgetItem, QHeaderView, QProgressBar, QSplitter, QMessageBox,
)

from jarvisai.ui import theme
from jarvisai.ui.icons import make_icon
from jarvisai.ui.widgets import ScrollSafeComboBox, SwitchBox, ui_font
from jarvisai.ui.pages.workflow_editor import WorkflowEditor


log = logging.getLogger(__name__)
TEXT = {
    "ru": {
        "up": "Выше", "down": "Ниже", "title": "Автоматизация", "back": "Назад к Jarvis", "macro": "Макрос",
        "scenario": "Сценарий", "condition": "Добавить условие", "window_condition": "Окно открыто",
        "app_condition": "Приложение запущено", "folder_condition": "Папка существует", "target": "Имя или путь",
        "condition_help": "Добавь команды между «если» и «конец».",
        "insert_target": "Укажи приложение или путь для условия.", "items": "Макросы и сценарии", "scenarios": "Сценарии", "memory": "Память", "history": "История",
        "new": "Создать", "save": "Сохранить", "delete": "Удалить", "run": "Запустить",
        "stop": "Остановить", "name": "Название и голосовая фраза", "enabled": "Включён",
        "steps": "Одна команда на строку. Порядок строк задаёт порядок действий.",
        "line_usage": "Строки  {used} / {limit}",
        "line_chars": "До {limit} символов на строку без пробелов.",
        "line_cap": "Достигнут лимит в {limit} строк.",
        "char_cap": "Не более {limit} символов на строку без пробелов.",
        "empty": "Здесь появятся сохранённые макросы и сценарии.",
        "commands": "Команды",
        "keys": "Tab — отступ · Shift+Tab — убрать отступ",
        "hint": "Например: открой VS Code\nоткрой проект C:\\Projects\\JarvisAI\nоткрой браузер\nразверни окно VS Code",
        "voice": "Голосом: «Джарвис, запусти {name}».",
        "memory_on": "Использовать долговременную память",
        "key": "Предпочтение", "kind": "Тип", "value": "Значение", "app": "Приложение",
        "folder": "Папка", "text": "Текст", "episode": "Серия", "remember": "Запомнить", "forget": "Забыть",
        "memory_hint": "Добавляй записи голосом или здесь. Сохранённые серии видны в списке. Для сценариев используй {{имя записи}}.",
        "saved": "Сохранено.", "ready": "Готово", "locked": "Макросы и память доступны на PRO/MAX.",
        "offline": "Командный модуль ещё не подключён.", "busy": "Сценарий выполняется.",
        "date": "Запуск", "status": "Состояние", "progress": "Шаги", "detail": "Результат",
        "running": "Выполняется", "success": "Выполнено", "failed": "Ошибка", "cancelled": "Остановлено",
        "denied": "Доступ закрыт", "interrupted": "Прервано при выходе", "pending": "Ожидает",
        "skipped": "Пропущено", "stop_requested": "Останавливаю после текущего действия…",
    },
    "en": {
        "up": "Move up", "down": "Move down", "title": "Automation", "back": "Back to Jarvis", "macro": "Macro",
        "scenario": "Scenario", "condition": "Add condition", "window_condition": "Window is open",
        "app_condition": "Application is running", "folder_condition": "Folder exists", "target": "Name or path",
        "condition_help": "Put commands under if or else and close the block with end.",
        "insert_target": "Enter an application or folder path.", "items": "Macros and scenarios", "scenarios": "Workflows", "memory": "Memory", "history": "History",
        "new": "New", "save": "Save", "delete": "Delete", "run": "Run", "stop": "Stop",
        "name": "Name and spoken trigger", "enabled": "Enabled",
        "steps": "One command per line. Lines execute in order.",
        "line_usage": "Lines  {used} / {limit}",
        "line_chars": "Up to {limit} non-space characters per line.",
        "line_cap": "The {limit}-line limit has been reached.",
        "char_cap": "Use at most {limit} non-space characters per line.",
        "empty": "Saved macros and scenarios will appear here.",
        "commands": "Commands",
        "keys": "Tab to indent · Shift+Tab to unindent",
        "hint": "Example: open VS Code\nopen project C:\\Projects\\JarvisAI\nopen browser\nmaximize VS Code",
        "voice": 'Say “Jarvis, run {name}”.', "memory_on": "Use long-term memory",
        "key": "Preference", "kind": "Type", "value": "Value", "app": "Application",
        "folder": "Folder", "text": "Text", "episode": "Episode", "remember": "Remember", "forget": "Forget",
        "memory_hint": "Add entries by voice or here. Saved episodes appear in the list. Use {{entry name}} in workflows.",
        "saved": "Saved.", "ready": "Ready", "locked": "Macros and memory require PRO/MAX.",
        "offline": "The command module is not connected yet.", "busy": "A workflow is running.",
        "date": "Started", "status": "Status", "progress": "Steps", "detail": "Result",
        "running": "Running", "success": "Completed", "failed": "Failed", "cancelled": "Stopped",
        "denied": "Access denied", "interrupted": "Interrupted at exit", "pending": "Pending",
        "skipped": "Skipped", "stop_requested": "Stopping after the current action…",
    },
}


class WorkflowListDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        item = QStyleOptionViewItem(option)
        if item.state & QStyle.StateFlag.State_Selected:
            item.state &= ~QStyle.StateFlag.State_HasFocus
        super().paint(painter, item, index)


class MacrosPage(QWidget):
    sound_requested = Signal(str)

    def __init__(self, tr, parent=None) -> None:
        super().__init__(parent)
        self.tr, self.service, self.runner = tr, None, None
        self.setObjectName("macrosPage")
        self.setStyleSheet("""
            #macrosPage QTabWidget::pane {
                background: palette(midlight); border: 1px solid palette(mid); border-radius: 12px;
            }
            #macrosPage QTabBar::tab {
                background: palette(button); color: palette(dark); padding: 9px 18px; border: none;
            }
            #macrosPage QTabBar::tab:selected { background: palette(alternate-base); color: palette(window-text); }
            #macrosPage QFrame[automationPanel="true"] {
                background: palette(midlight); border: 1px solid palette(mid);
                border-radius: 10px;
            }
            #macrosPage QLabel[muted="true"] { color: palette(dark); }
            #macrosPage QLabel#workflowQuota {
                color: palette(dark); background: transparent; border-radius: 4px;
                padding: 4px 9px; font-weight: 500;
            }
            #macrosPage QPushButton#workflowDelete { color: #cf5368; }
            #macrosPage QPushButton#workflowDelete:disabled { color: palette(dark); }
            #macrosPage QListWidget, #macrosPage QPlainTextEdit, #macrosPage QTableWidget {
                background: palette(light); color: palette(window-text); border: 1px solid palette(mid);
                border-radius: 8px; padding: 6px; selection-background-color: palette(highlight);
                alternate-background-color: palette(alternate-base); gridline-color: palette(mid);
            }
            #macrosPage QListWidget#workflowList {
                background: transparent; border: none; padding: 0; outline: none;
            }
            #macrosPage QListWidget::item { padding: 10px; border-radius: 8px; margin-bottom: 3px; }
            #macrosPage QListWidget::item:hover { background: palette(alternate-base); }
            #macrosPage QListWidget::item:selected { background: palette(highlight); border-left: 3px solid #60b6ff; color: palette(highlighted-text); }
            #macrosPage QPlainTextEdit#workflowCommands:focus { border-color: #6cadd9; }
            #macrosPage QSplitter::handle { background: transparent; }
            #macrosPage QSplitter::handle:hover { background: rgba(110, 180, 230, 55); }
            #macrosPage QHeaderView::section {
                background: palette(alternate-base); color: palette(window-text); border: none; padding: 8px;
            }
            #macrosPage QTableCornerButton::section { background: palette(alternate-base); border: none; }
            #macrosPage QProgressBar {
                background: palette(base); color: palette(window-text); border: none; border-radius: 5px;
                min-height: 6px; max-height: 6px;
            }
            #macrosPage QProgressBar::chunk { background: #317dec; border-radius: 5px; }
        """)
        self._cancel = lambda: None
        self._selected = ""
        self._rows = []
        self._memory_rows = []
        self._rendered_history = None
        self._busy = False
        self._labels = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 5, 0, 6)
        layout.setSpacing(10)
        self.title = QLabel()
        self.title.setFont(ui_font(25, bold=True))
        header = QHBoxLayout()
        header.setContentsMargins(4, 2, 4, 4)
        header.addWidget(self.title, 1)
        self.back_button = self._button(header, "back", lambda: None)
        self.back_button.setObjectName("automationBack")
        self.back_button.setIcon(make_icon("chevron_left", QColor(*theme.ICON_BLUE), 18))
        self.back_button.setIconSize(QSize(18, 18))
        header.setAlignment(self.back_button, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(10)
        inventory = QFrame()
        inventory.setMaximumWidth(330)
        inventory.setProperty("automationPanel", True)
        inventory_layout = QVBoxLayout(inventory)
        inventory_layout.setContentsMargins(12, 12, 12, 12)
        self.list_heading = QLabel()
        self.list_heading.setFont(ui_font(15, bold=True))
        self.list_heading.setWordWrap(True)
        inventory_layout.addWidget(self.list_heading)
        self.new_button = self._button(inventory_layout, "new", self.new)
        self.list = QListWidget()
        self.list.setObjectName("workflowList")
        self.list.setItemDelegate(WorkflowListDelegate(self.list))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setWordWrap(True)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.currentRowChanged.connect(self._select)
        self.empty_list = QLabel()
        self.empty_list.setProperty("muted", True)
        self.empty_list.setWordWrap(True)
        inventory_layout.addWidget(self.empty_list)
        inventory_layout.addWidget(self.list, 1)
        self.delete_button = self._button(inventory_layout, "delete", self.delete)
        self.delete_button.setObjectName("workflowDelete")
        splitter.addWidget(inventory)

        editor = QFrame()
        editor.setProperty("automationPanel", True)
        fields = QVBoxLayout(editor)
        fields.setContentsMargins(18, 16, 18, 14)
        fields.setSpacing(7)
        self.name = QLineEdit()
        metadata = QHBoxLayout()
        fields.addWidget(self.name)
        self.workflow_kind = ScrollSafeComboBox()
        self.workflow_kind.addItem("", "macro")
        self.workflow_kind.addItem("", "scenario")
        metadata.addWidget(self.workflow_kind)
        metadata.addStretch()
        self.enabled = SwitchBox()
        self.enabled.setChecked(True)
        metadata.addWidget(self.enabled)
        fields.addLayout(metadata)

        editor_header = QHBoxLayout()
        self.commands_heading = QLabel()
        self.commands_heading.setFont(ui_font(15, bold=True))
        editor_header.addWidget(self.commands_heading)
        editor_header.addStretch()
        self.usage = QLabel()
        self.usage.setObjectName("workflowQuota")
        editor_header.addWidget(self.usage)
        fields.addLayout(editor_header)
        self.instructions = QLabel()
        self.instructions.setProperty("muted", True)
        self.instructions.setWordWrap(True)
        fields.addWidget(self.instructions)
        self.commands = WorkflowEditor()
        self.commands.setObjectName("workflowCommands")
        self.commands.runFromLine.connect(lambda line: self.run(start_line=line))
        self.commands.blockCountChanged.connect(self._update_usage)
        fields.addWidget(self.commands, 1)

        self.condition_row = QWidget()
        condition_layout = QHBoxLayout(self.condition_row)
        condition_layout.setContentsMargins(0, 0, 0, 0)
        self.condition_kind = ScrollSafeComboBox()
        self.condition_kind.addItems(["", "", ""])
        condition_layout.addWidget(self.condition_kind)
        self.condition_target = QLineEdit()
        self.condition_target.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        condition_layout.addWidget(self.condition_target, 1)
        self.condition_button = self._button(condition_layout, "condition", self._insert_condition)
        fields.addWidget(self.condition_row)
        self.workflow_kind.currentIndexChanged.connect(self._sync_kind)
        order = QHBoxLayout()
        self.up_button = self._button(order, "up", lambda: self._move_line(-1))
        self.down_button = self._button(order, "down", lambda: self._move_line(1))
        order.addStretch()
        self.voice_hint = QLabel()
        self.voice_hint.setWordWrap(True)
        self.voice_hint.setProperty("muted", True)
        fields.addLayout(order)
        order.addWidget(self.voice_hint)
        splitter.addWidget(editor)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([248, 790])
        layout.addWidget(splitter, 1)

        footer = QFrame()
        footer.setProperty("automationPanel", True)
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(12, 9, 12, 9)
        footer_layout.setSpacing(6)
        bar = QHBoxLayout()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setProperty("muted", True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.status, 1)
        self.commands.limitReached.connect(self._show_limit)
        self.save_button = self._button(bar, "save", self.save)
        self.save_button.setShortcut(QKeySequence.StandardKey.Save)
        self.stop_button = self._button(bar, "stop", self.stop)
        self.run_button = self._button(bar, "run", lambda _checked=False: self.run(start_line=1))
        self.run_button.setObjectName("primary")
        footer_layout.addLayout(bar)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        footer_layout.addWidget(self.progress)
        layout.addWidget(footer)

        memory = self.memory_panel = QWidget(self)
        memory.hide()
        self.memory_status = QLabel()
        self.memory_status.setWordWrap(True)
        mem = QVBoxLayout(memory)
        self.memory_on = SwitchBox()
        self.memory_on.toggled.connect(self._toggle_memory)
        mem.addWidget(self.memory_on)
        self.memory_hint = QLabel()
        self.memory_hint.setWordWrap(True)
        mem.addWidget(self.memory_hint)
        self.memory_table = QTableWidget(0, 3)
        self.memory_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.memory_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.memory_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.memory_table.itemSelectionChanged.connect(self._select_memory)
        mem.addWidget(self.memory_table, 1)
        row = QHBoxLayout()
        self.key, self.value = QLineEdit(), QLineEdit()
        self.kind = ScrollSafeComboBox()
        for kind in ("app", "folder", "text", "episode"):
            self.kind.addItem("", kind)
        self.kind.model().item(self.kind.findData("episode")).setEnabled(False)
        row.addWidget(self.key)
        row.addWidget(self.kind)
        row.addWidget(self.value, 1)
        self.remember_button = self._button(row, "remember", self.remember)
        self.forget_button = self._button(row, "forget", self.forget)
        self.kind.currentIndexChanged.connect(self._memory_fields)
        mem.addLayout(row)
        mem.addWidget(self.memory_status)
        history = self.history_panel = QWidget(self)
        history.hide()
        journal = QVBoxLayout(history)
        self.history_table = QTableWidget(0, 4)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.history_table.itemSelectionChanged.connect(self._history_details)
        journal.addWidget(self.history_table, 1)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        journal.addWidget(self.details)
        actions = QHBoxLayout()
        self.clear_runs = QPushButton()
        self.clear_runs.setEnabled(False)
        self.clear_runs.clicked.connect(self._clear_run_history)
        actions.addWidget(self.clear_runs)
        actions.addStretch()
        journal.addLayout(actions)
        for label in (self.status, self.voice_hint, self.memory_status):
            label.setTextFormat(Qt.TextFormat.PlainText)
        self._timer = QTimer(self)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self.refresh)
        self.retranslate()

    def t(self, key):
        return TEXT.get(self.tr.lang, TEXT["ru"]).get(key, key)

    def _button(self, layout, key, callback):
        button = QPushButton()
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(callback)
        layout.addWidget(button)
        self._labels.append((button, key))
        return button

    def attach(self, service, runner, cancel) -> None:
        self.service, self.runner, self._cancel = service, runner, cancel
        self._timer.start()
        self.refresh()
        if service.allowed() and self._rows:
            self.list.setCurrentRow(0)
        else:
            self.status.setText(self.t("ready") if service.allowed() else self.t("locked"))

    def _guard(self, action, *, memory=False):
        status = self.memory_status if memory else self.status
        try:
            if self.service is None:
                raise ValueError(self.t("offline"))
            self.service.require_pro()
            action()
        except (ValueError, PermissionError, OSError) as exc:
            status.setText(str(exc))
        except Exception:
            log.exception("macro storage operation failed")
            status.setText("Не удалось сохранить данные." if self.tr.lang == "ru" else "Could not save data.")

    def new(self):
        self._selected = ""
        self.progress.hide()
        self.list.setCurrentRow(-1)
        self.name.clear()
        self.commands.clear()
        self.status.setText(self.t("ready"))
        self.name.setFocus()
        self.enabled.setChecked(True)
        self.workflow_kind.setCurrentIndex(0)
        self.voice_hint.clear()
        self.delete_button.setEnabled(False)
        self.run_button.setEnabled(False)

    def _select(self, index):
        if not 0 <= index < len(self._rows):
            return
        row = self._rows[index]
        self._selected = row["id"]
        self._rendered_history = None
        self.status.setText(self.t("ready"))
        self.progress.hide()
        self.name.setText(row["name"])
        self.commands.setPlainText("\n".join(row["commands"]))
        self.enabled.setChecked(bool(row["enabled"]))
        self.workflow_kind.setCurrentIndex(self.workflow_kind.findData(row["kind"]))
        self.voice_hint.setText(self.t("voice").format(name=row["name"]))
        available = self.service is not None and self.service.allowed() and not self._busy and not self.service.active
        self.run_button.setEnabled(available)
        self.delete_button.setEnabled(available)

    def _sync_kind(self):
        kind = self.workflow_kind.currentData()
        scenario = kind == "scenario"
        if self.service is not None:
            allowed = self.service.allowed()
            lines = self.service.max_lines(kind) if allowed else 0
            chars = self.service.max_chars() if allowed else 0
            if self.commands.max_lines != lines or self.commands.max_chars != chars:
                self.commands.set_limits(lines, chars)
        self.condition_row.setVisible(scenario)
        self.instructions.setText(self.t("condition_help" if scenario else "steps"))
        self.commands.setPlaceholderText("" if scenario else ("Например, открой браузер" if self.tr.lang == "ru" else "For example, open browser"))
        self._update_usage()

    def _update_usage(self, *_args):
        limit = self.commands.max_lines
        used = self.commands.blockCount() if limit else 0
        self.usage.setText(self.t("line_usage").format(used=used, limit=limit))
        self.usage.setToolTip(self.t("line_chars").format(limit=self.commands.max_chars))
        self.usage.setStyleSheet("color: palette(bright-text); background: palette(button);" if limit and used >= limit else "")

    def _show_limit(self, reason):
        key, maximum = ("line_cap", self.commands.max_lines) if reason == "lines" else (
            "char_cap", self.commands.max_chars)
        self.status.setText(self.t(key).format(limit=maximum))

    def _insert_condition(self):
        target = self.condition_target.text().strip()
        if not target:
            self.status.setText(self.t("insert_target"))
            return
        ru = self.tr.lang == "ru"
        kind = self.condition_kind.currentIndex()
        folder = kind == 2
        if ru:
            predicate = f"папка {target} существует" if folder else f"{target} {'запущен' if kind == 1 else 'открыт'}"
            condition = f"если {predicate}:"
            else_line, end_line = "иначе:", "конец"
        else:
            predicate = f"folder {target} exists" if folder else f"{target} is {'running' if kind == 1 else 'open'}"
            condition = f"if {predicate}:"
            else_line, end_line = "else:", "end"

        from jarvisai.workflows.condition_templates import ConditionTemplateError, make_condition_template
        current = self.commands.toPlainText()
        used = len(current.split("\n")) if current else 0
        try:
            text = make_condition_template(current, self.commands.max_lines,
                                           self.commands.max_chars, condition,
                                           else_line, end_line)
        except ConditionTemplateError as exc:
            if exc.reason == "lines":
                self.status.setText(
                    (f"Для нового условия нужно минимум 3 строки; свободно {exc.available}. "
                     "Удали лишние строки или добавь условие вместо существующих команд."
                     if ru else
                     f"A new condition needs at least 3 lines; {exc.available} remain. "
                     "Remove lines or replace existing commands.")
                )
            else:
                self.status.setText(
                    (f"Условие длиннее лимита {self.commands.max_chars} символов без пробелов. "
                     "Сократи название объекта." if ru else
                     f"Condition exceeds the {self.commands.max_chars} non-space character limit. "
                     "Shorten the target.")
                )
            return
        self.commands.appendPlainText(text)
        # Place the cursor in the new body line, where the next command belongs.
        body = self.commands.document().findBlockByNumber(used + 1)
        if body.isValid():
            cursor = self.commands.textCursor()
            cursor.setPosition(body.position() + len(body.text()))
            self.commands.setTextCursor(cursor)
        self.commands.setFocus()

    def _move_line(self, delta):
        cursor = self.commands.textCursor()
        document = cursor.document()
        index = cursor.blockNumber()
        target = index + delta
        if not 0 <= target < document.blockCount():
            return
        first = document.findBlockByNumber(min(index, target))
        second = first.next()
        swapped = second.text() + "\n" + first.text()
        cursor.setPosition(first.position())
        cursor.setPosition(second.position() + second.length() - 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(swapped)
        cursor.setPosition(document.findBlockByNumber(target).position())
        self.commands.setTextCursor(cursor)
        self.commands.setFocus()

    def save(self):
        def perform():
            commands = [line.rstrip() for line in self.commands.toPlainText().splitlines() if line.strip()]
            self._selected = self.service.save(self._selected, self.name.text(), commands,
                                               self.enabled.isChecked(), self.workflow_kind.currentData())
            self.refresh()
            self.voice_hint.setText(self.t("voice").format(name=self.name.text().strip()))
            self.status.setText(self.t("saved"))
        self._guard(perform)

    def delete(self):
        def perform():
            self.service.delete(self._selected)
            self.new()
            self.refresh()
        self._guard(perform)

    def run(self, start_line: int = 1):
        def perform():
            if self._busy or self.service.active:
                raise ValueError(self.t("busy"))
            row = next((r for r in self._rows if r["id"] == self._selected), None)
            if row is None:
                raise ValueError(self.t("save"))
            visible_commands = [line.rstrip() for line in self.commands.toPlainText().splitlines() if line.strip()]
            if (row["commands"] != visible_commands or row["name"] != self.name.text().strip()
                    or bool(row["enabled"]) != self.enabled.isChecked()
                    or row["kind"] != self.workflow_kind.currentData()):
                raise ValueError("Сначала сохрани изменения." if self.tr.lang == "ru" else "Save your changes first.")
            self._busy = True
            # The selected row already has a stable workflow ID. Sending its
            # display name through voice NLU can falsely return "not found".
            self.runner.submit_workflow(row["id"], self._finished, start_line=start_line)
            self.sound_requested.emit("workflow_start")
            self.refresh()
            # The previous run may have ended at 85% (or any other value).
            # Don't display that as progress for a newly queued execution.
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self.progress.show()
        self._guard(perform)

    def _finished(self, reply):
        self._busy = False
        self.refresh()
        self.status.setText(reply.text)
        self.sound_requested.emit("workflow_done" if reply.ok else "workflow_error")

    def stop(self):
        self._cancel()
        self.status.setText(self.t("stop_requested"))

    def _toggle_memory(self, enabled):
        if self.service is not None:
            self._guard(lambda: self.service.store.set_memory_enabled(enabled), memory=True)

    def _select_memory(self):
        index = self.memory_table.currentRow()
        if 0 <= index < len(self._memory_rows):
            row = self._memory_rows[index]
            self.key.setText(row["key"])
            self.value.setText(row["value"])
            self.kind.setCurrentIndex(self.kind.findData(row["kind"]))

    def _memory_fields(self):
        episode = self.kind.currentData() == "episode"
        self.key.setReadOnly(episode)
        self.value.setReadOnly(episode)
        self.remember_button.setEnabled(not episode and self.kind.isEnabled())

    def remember(self):
        def perform():
            self.service.remember(self.key.text(), self.kind.currentData(), self.value.text())
            self.refresh()
            self.memory_status.setText(self.t("saved"))
        self._guard(perform, memory=True)

    def forget(self):
        def perform():
            from jarvisai.workflows.service import voice_key
            self.service.store.forget(voice_key(self.key.text()))
            self.key.clear()
            self.value.clear()
            if self.kind.currentData() == "episode":
                self.kind.setCurrentIndex(self.kind.findData("text"))
            self.refresh()
        self._guard(perform, memory=True)

    def refresh(self):
        allowed = self.service is not None and self.service.allowed()
        tier_limit = self.service.max_lines(self.workflow_kind.currentData()) if allowed else 0
        tier_chars = self.service.max_chars() if allowed else 0
        if self.commands.max_lines != tier_limit or self.commands.max_chars != tier_chars:
            self.commands.set_limits(tier_limit, tier_chars)
            self._sync_kind()
        active = self._busy or (self.service is not None and self.service.active)
        for widget in (self.new_button, self.save_button, self.delete_button, self.name,
                       self.commands, self.enabled, self.up_button, self.down_button, self.memory_on, self.key, self.kind, self.value,
                       self.remember_button, self.forget_button, self.workflow_kind,
                       self.condition_kind, self.condition_target, self.condition_button):
            widget.setEnabled(allowed and not active)
        self.run_button.setEnabled(allowed and not active and bool(self._selected))
        self.stop_button.setEnabled(active)
        self.delete_button.setEnabled(allowed and not active and bool(self._selected))
        self.list.setEnabled(allowed and not active)
        self._memory_fields()
        if not allowed:
            self.name.clear()
            self.commands.clear()
            self.voice_hint.clear()
            self.key.clear()
            self.value.clear()
            self.memory_table.setRowCount(0)
            self.history_table.setRowCount(0)
            self.clear_runs.setEnabled(False)
            self.details.clear()
            self.list.clear()
            self.empty_list.hide()
            self.progress.hide()
            self._rows, self._memory_rows = [], []
            self._rendered_history = None
            self.memory_status.setText(self.t("locked"))
            self.status.setText(self.t("locked") if self.service else self.t("offline"))
            return
        try:
            self._refresh_data()
        except Exception:
            log.exception("macro page refresh failed")
            self.status.setText("Ошибка чтения данных." if self.tr.lang == "ru" else "Could not read data.")

    def _refresh_data(self):
        rows = self.service.store.workflows()
        if rows != self._rows:
            self._rows = rows
            self.list.blockSignals(True)
            self.list.clear()
            for row in rows:
                self.list.addItem(f'{row["name"]}\n{self.t(row["kind"])}')
                self.list.item(self.list.count() - 1).setToolTip(row["name"])
            selected = next((i for i, r in enumerate(rows) if r["id"] == self._selected), -1)
            self.list.setCurrentRow(selected)
            self.list.blockSignals(False)
        self.empty_list.setVisible(not rows)
        self.memory_on.blockSignals(True)
        self.memory_on.setChecked(self.service.store.memory_enabled())
        self.memory_on.blockSignals(False)
        memory_rows = self.service.preferences()
        if memory_rows != self._memory_rows:
            self._memory_rows = memory_rows
            self.memory_table.blockSignals(True)
            self.memory_table.setRowCount(len(memory_rows))
            for i, row in enumerate(memory_rows):
                for col, value in enumerate((row["key"], self.t(row["kind"]), row["value"])):
                    self.memory_table.setItem(i, col, QTableWidgetItem(value))
            self.memory_table.blockSignals(False)
        runs = self.service.store.history()
        self.clear_runs.setEnabled(any(run["status"] != "running" for run in runs))
        current = next((run for run in runs if run.get("workflow_id") == self._selected), None)
        self.progress.setVisible(bool(current) or self._busy)
        if runs != self._rendered_history:
            self._rendered_history = runs
            self.history_table.setRowCount(len(runs))
            from datetime import datetime
            for i, run in enumerate(runs):
                omitted = self._branch_skips(run)
                values = (datetime.fromtimestamp(run["started"]).strftime("%d.%m %H:%M"), run["name"],
                          self.t(run["status"]), f'{run["completed"]}/{run["total"] - omitted}')
                for col, value in enumerate(values):
                    self.history_table.setItem(i, col, QTableWidgetItem(value))
            if current:
                omitted = self._branch_skips(current)
                self.progress.setRange(0, max(1, current["total"] - omitted))
                self.progress.setValue(current["completed"])
                if current["status"] == "running":
                    active_step = next((step for step in current["steps"] if step["status"] == "running"), None)
                    label = active_step["label"] if active_step else current["name"]
                    self.status.setText(self.t("running") + " · " + label)
                else:
                    # A failed workflow deliberately retains completed/total progress.
                    # Make its terminal status visible instead of leaving "Running · step".
                    failed_step = next((step for step in current["steps"] if step["status"] == "failed"), None)
                    state = self.t(current["status"])
                    if current["detail"]:
                        self.status.setText(state + " · " + current["detail"])
                    elif failed_step is not None:
                        details = failed_step["detail"] or current["detail"]
                        summary = f'{state} · {failed_step.get("source_line") or failed_step["position"] + 1}: {failed_step["label"]}'
                        self.status.setText(summary + (f' — {details}' if details else ''))
                    else:
                        self.status.setText(state)
            self._history_details()
        self.run_button.setEnabled(not self._busy and not self.service.active and bool(self._selected))

    @staticmethod
    def _branch_skips(run):
        return sum(step["status"] == "skipped" and (run["status"] == "success" or
                   step["detail"] == "Условие выбрало другую ветку." or
                   step["detail"].startswith("Начато со строки ")) for step in run["steps"])

    def _clear_run_history(self) -> None:
        if self.service is None or not self.service.allowed():
            return
        t = self.tr.t
        buttons = QMessageBox.StandardButton
        title = t("log.automation.clear")
        if QMessageBox.question(self.history_panel, title, t("log.automation.clear_confirm"),
                                buttons.Yes | buttons.No, buttons.No) != buttons.Yes:
            return
        try:
            self.service.clear_run_history()
        except Exception:
            log.exception("could not clear automation history")
            QMessageBox.warning(self.history_panel, title, t("log.clear_failed"))
            return
        self.details.clear()
        self.refresh()

    def _history_details(self):
        index = self.history_table.currentRow()
        if self._rendered_history and 0 <= index < len(self._rendered_history):
            run = self._rendered_history[index]
            lines = [f'{step.get("source_line") or step["position"] + 1}. {step["label"]} — {self.t(step["status"])}'
                     + (f' ({step["detail"]})' if step["detail"] else "") for step in run["steps"]]
            self.details.setPlainText("\n".join(lines) + "\n" + run["detail"])

    def retranslate(self):
        self.title.setText(self.t("title"))
        self.name.setPlaceholderText(self.t("name"))
        self.enabled.setText(self.t("enabled"))
        self.list_heading.setText(self.t("items"))
        self.list.setAccessibleName(self.t("items"))
        self.commands_heading.setText(self.t("commands"))
        self.commands.setAccessibleName(self.t("commands"))
        self.commands.setAccessibleDescription(self.t("keys"))
        self.empty_list.setText(self.t("empty"))
        self.name.setAccessibleName(self.t("name"))
        self.condition_target.setAccessibleName(self.t("target"))
        for index, key in enumerate(("macro", "scenario")):
            self.workflow_kind.setItemText(index, self.t(key))
        for index, key in enumerate(("window_condition", "app_condition", "folder_condition")):
            self.condition_kind.setItemText(index, self.t(key))
        self.condition_target.setPlaceholderText(self.t("target"))
        self._sync_kind()
        self.memory_on.setText(self.t("memory_on"))
        self.memory_hint.setText(self.t("memory_hint"))
        self.key.setPlaceholderText(self.t("key"))
        self.value.setPlaceholderText(self.t("value"))
        self.memory_table.setHorizontalHeaderLabels([self.t(k) for k in ("key", "kind", "value")])
        self.clear_runs.setText(self.tr.t("log.automation.clear"))
        self.history_table.setHorizontalHeaderLabels([self.t(k) for k in ("date", "name", "status", "progress")])
        for i, kind in enumerate(("app", "folder", "text", "episode")):
            self.kind.setItemText(i, self.t(kind))
        for button, key in self._labels:
            button.setText(self.t(key))
        self._rows = []
        self._memory_rows = []
        self._rendered_history = None
        self.refresh()
