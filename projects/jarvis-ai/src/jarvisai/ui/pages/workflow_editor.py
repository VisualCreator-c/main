"""IDE-like command editor with immediate tier quotas and safe clipboard paste.

Limits are also enforced by WorkflowService. Loading an old over-limit workflow
never truncates it; the editor allows edits that reduce existing violations.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QTextCursor, QTextFormat
from PySide6.QtWidgets import QPlainTextEdit, QTextEdit, QWidget

from jarvisai.workflows.limits import MAX_MAX_CHARS, PRO_MAX_LINES, editor_excess


class _LineGutter(QWidget):
    def __init__(self, editor: "WorkflowEditor") -> None:
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self.editor.line_number_width(), 0)

    def paintEvent(self, event) -> None:
        self.editor.paint_line_numbers(event)


class WorkflowEditor(QPlainTextEdit):
    """Line numbers and immediate command quotas for typing and clipboard.

    Loading an old MAX workflow while on PRO is allowed for viewing. Edits are
    accepted if they do not worsen existing violations. Nothing is silently
    clipped: invalid paste is rejected with a visible status message.
    """

    limitReached = Signal(str)
    runFromLine = Signal(int)  # context-menu action; no changes to page layout

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.max_lines = PRO_MAX_LINES
        self.max_chars = MAX_MAX_CHARS
        self._last_text = ""
        self._loading = False
        self._restoring = False
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setTabStopDistance(4 * self.fontMetrics().horizontalAdvance(" "))
        self._gutter = _LineGutter(self)
        self.blockCountChanged.connect(self._refresh_line_width)
        self.updateRequest.connect(self._refresh_gutter)
        self.textChanged.connect(self._validate_live)
        self.textChanged.connect(self._highlight_current_line)
        self.cursorPositionChanged.connect(self._highlight_current_line)
        self._refresh_line_width()
        self._highlight_current_line()

    def _highlight_current_line(self) -> None:
        selection = QTextEdit.ExtraSelection()
        selection.cursor = self.textCursor()
        selection.cursor.clearSelection()
        selection.format.setBackground(self.palette().alternateBase())
        selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        self.setExtraSelections([] if self.document().isEmpty() else [selection])
        self._gutter.update()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "_gutter"):
            self._highlight_current_line()

    def set_limits(self, max_lines: int, max_chars: int = MAX_MAX_CHARS) -> None:
        self.max_lines = max(0, int(max_lines))
        self.max_chars = max(0, int(max_chars))
        self._refresh_line_width()
        self._gutter.update()
        # Deliberately do not trim or clear workflows saved under another tier.

    def setPlainText(self, text: str) -> None:
        self._loading = True
        try:
            super().setPlainText(text)
            self._last_text = self.toPlainText()
        finally:
            self._loading = False

    def _excess(self, text: str) -> tuple[int, int]:
        return editor_excess(text, self.max_lines, self.max_chars)

    def _violation(self, before: str, after: str) -> str:
        old_lines, old_chars = self._excess(before)
        new_lines, new_chars = self._excess(after)
        if new_lines > old_lines:
            return "lines"
        if new_chars > old_chars:
            return "chars"
        return ""

    def _validate_live(self) -> None:
        if self._loading or self._restoring:
            return
        current = self.toPlainText()
        reason = self._violation(self._last_text, current)
        if not reason:
            self._last_text = current
            return
        # Catch other document mutations, including IME commits and drops.
        cursor_position = self.textCursor().position()
        self._restoring = True
        try:
            super().setPlainText(self._last_text)
            cursor = self.textCursor()
            cursor.setPosition(min(cursor_position, self.document().characterCount() - 1))
            self.setTextCursor(cursor)
        finally:
            self._restoring = False
        self.limitReached.emit(reason)

    def _text_after_insert(self, text: str) -> str:
        """Preview using Qt cursors because selection offsets are in UTF-16."""
        cursor = self.textCursor()
        document = self.document()
        before = QTextCursor(document)
        before.setPosition(cursor.selectionStart(), QTextCursor.MoveMode.KeepAnchor)
        after = QTextCursor(document)
        after.setPosition(cursor.selectionEnd())
        after.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        return (before.selectedText().replace("\u2029", "\n") + text
                + after.selectedText().replace("\u2029", "\n"))

    def insertFromMimeData(self, source) -> None:
        if not source.hasText():
            return
        pasted = (source.text().replace("\r\n", "\n").replace("\r", "\n")
                  .replace("\u2029", "\n").replace("\u2028", "\n"))
        current = self.toPlainText()
        proposed = self._text_after_insert(pasted)
        # A clipboard terminator should not create a spare row at the cap.
        excess = self._excess(proposed)[0] - self._excess(current)[0]
        at_end = self.textCursor().selectionEnd() == self.document().characterCount() - 1
        if excess > 0 and at_end and pasted.endswith("\n"):
            pasted = pasted[:max(len(pasted.rstrip("\n")), len(pasted) - excess)]
            proposed = self._text_after_insert(pasted)
        reason = self._violation(current, proposed)
        if reason:
            self.limitReached.emit(reason)
            return
        self.insertPlainText(pasted)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        modifiers = event.modifiers()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            reason = self._violation(self.toPlainText(), self._text_after_insert("\n"))
            if reason:
                self.limitReached.emit(reason)
                event.accept()
                return
        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and not (
            modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        ):
            unindent = key == Qt.Key.Key_Backtab or bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
            self._indent_lines(unindent=unindent)
            event.accept()
            return
        super().keyPressEvent(event)

    def _indent_lines(self, *, unindent: bool = False) -> None:
        """Tab inserts four spaces; selected lines shift as a single undo step.

        Shift+Tab decreases indentation (also recognises literal tabs from
        workflows created in other editors). No literal tab is inserted.
        """
        original = self.textCursor()
        if not original.hasSelection() and not unindent:
            original.insertText("    ")
            return

        document = self.document()
        start = document.findBlock(original.selectionStart()).blockNumber()
        finish = document.findBlock(original.selectionEnd()).blockNumber()
        if original.hasSelection() and finish > start:
            end_block = document.findBlock(original.selectionEnd())
            if original.selectionEnd() == end_block.position():
                finish -= 1  # selected range ends at start of next line
        selected = original.hasSelection()
        column = original.positionInBlock()
        changed_on_current = 0

        cursor = QTextCursor(document)
        cursor.beginEditBlock()
        try:
            # Work backwards so earlier line offsets stay stable while editing.
            for number in range(finish, start - 1, -1):
                block = document.findBlockByNumber(number)
                if not block.isValid():
                    continue
                line = block.text()
                cursor.setPosition(block.position())
                if not unindent:
                    cursor.insertText("    ")
                    delta = 4
                else:
                    spaces = len(line) - len(line.lstrip(" "))
                    remove = min(4, spaces) if spaces else (1 if line.startswith("\t") else 0)
                    if not remove:
                        continue
                    cursor.setPosition(block.position() + remove, QTextCursor.MoveMode.KeepAnchor)
                    cursor.removeSelectedText()
                    delta = -remove
                if number == start:
                    changed_on_current = delta
        finally:
            cursor.endEditBlock()

        updated = self.textCursor()
        if selected:
            first = document.findBlockByNumber(start)
            last = document.findBlockByNumber(finish)
            updated.setPosition(first.position())
            updated.setPosition(last.position() + len(last.text()), QTextCursor.MoveMode.KeepAnchor)
        else:
            block = document.findBlockByNumber(start)
            updated.setPosition(block.position() + min(len(block.text()), max(0, column + changed_on_current)))
        self.setTextCursor(updated)

    def line_number_width(self) -> int:
        count = max(1, self.blockCount(), self.max_lines)
        digits = len(str(count))
        return 15 + self.fontMetrics().horizontalAdvance("9") * digits

    def _refresh_line_width(self, *_args) -> None:
        self.setViewportMargins(self.line_number_width(), 0, 0, 0)

    def _refresh_gutter(self, rect, dy: int) -> None:
        if dy:
            self._gutter.scroll(0, dy)
        else:
            self._gutter.update(0, rect.y(), self._gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._refresh_line_width()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        rect = self.contentsRect()
        self._gutter.setGeometry(QRect(rect.left(), rect.top(), self.line_number_width(), rect.height()))

    def paint_line_numbers(self, event) -> None:
        painter = QPainter(self._gutter)
        painter.fillRect(event.rect(), self.palette().light())
        active_line = self.textCursor().blockNumber()
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                if number == active_line:
                    painter.fillRect(1, top + 2, 2, max(1, self.fontMetrics().height() - 4), QColor("#63b5fa"))
                painter.setPen(self.palette().color(QPalette.ColorRole.Link if number == active_line else QPalette.ColorRole.Dark))
                painter.drawText(0, top, self._gutter.width() - 7,
                                 self.fontMetrics().height(),
                                 Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                                 str(number + 1))
            block = block.next()
            number += 1
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height()) if block.isValid() else top

    def contextMenuEvent(self, event) -> None:
        menu = self.createStandardContextMenu()
        try:
            line = self.cursorForPosition(event.pos()).blockNumber() + 1
            if self.toPlainText().strip() and 1 <= line <= self.blockCount():
                menu.addSeparator()
                action = menu.addAction(f"Запустить со строки {line}")
                action.triggered.connect(lambda _checked=False, selected=line: self.runFromLine.emit(selected))
            menu.exec(event.globalPos())
        finally:
            menu.deleteLater()
