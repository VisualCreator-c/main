"""RC9: pasted workflows are preserved; Tab/Shift+Tab use four spaces."""
from __future__ import annotations

import importlib.util
import os
import unittest

from jarvisai.workflows.limits import editor_excess, validate_workflow_lines
from jarvisai.licensing.tiers import Tier


SAMPLE = "\n".join((
    "открой Happ",
    "подожди 0.5 сек.",
    "если текст CONNECTED в окне Happ есть:",
    "    нажми Отключить",
    "конец",
    "подожди 0.5 сек.",
    "если клаудфлэр запущен:",
    "    пропусти",
    "иначе:",
    "    открой клаудфлэр",
    "конец",
    "если текст Отключено в окне клаудфлэр есть:",
    "    нажми Подключить",
    "    подожди 2.5 сек.",
    "конец",
    "открой YouTube в Яндексе",
    "подожди 0.4 сек.",
    "найди там песня 67",
    "подожди 0.5 сек.",
    "запусти первое видео",
))


class ClipboardQuotaParityTests(unittest.TestCase):
    def test_exactly_twenty_steps_with_clipboard_trailing_newline(self):
        self.assertEqual(len(SAMPLE.splitlines()), 20)
        self.assertEqual(editor_excess(SAMPLE + "\r\n", 20, 60), (1, 0))
        self.assertEqual(editor_excess("\n\n" + SAMPLE + "\n  \n", 20, 60), (4, 0))
        validate_workflow_lines([s for s in (SAMPLE + "\n").splitlines() if s.strip()], Tier.MAX, "scenario")

    def test_empty_lines_do_not_count_but_actual_commands_do(self):
        self.assertEqual(editor_excess(" ", 20, 60), (0, 0))
        self.assertEqual(editor_excess("a\n\n b\n", 2, 60), (2, 0))
        self.assertEqual(editor_excess("a\n b\n c\n", 2, 60), (2, 0))
        self.assertEqual(editor_excess("a" * 61 + "    ", 20, 60), (0, 1))
        self.assertEqual(editor_excess("a" * 60 + " \t", 20, 60), (0, 0))


try:
    REAL_QT = importlib.util.find_spec("PySide6") is not None
except (ImportError, ValueError):
    REAL_QT = False

if REAL_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QMimeData, Qt, QEvent
    from PySide6.QtGui import QKeyEvent, QTextCursor
    from PySide6.QtWidgets import QApplication
    from jarvisai.ui.pages.workflow_editor import WorkflowEditor


@unittest.skipUnless(REAL_QT, "Requires real Qt keyboard and clipboard processing")
class RealQtScenarioEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.editor = WorkflowEditor()
        self.editor.set_limits(20, 60)
        self.editor.show()
        self.addCleanup(self.editor.close)

    def press(self, key, modifiers=None):
        modifiers = modifiers if modifiers is not None else Qt.KeyboardModifier.NoModifier
        event = QKeyEvent(QEvent.Type.KeyPress, key, modifiers)
        self.editor.keyPressEvent(event)

    def paste(self, value):
        mime = QMimeData()
        mime.setText(value)
        self.editor.insertFromMimeData(mime)

    def test_ctrl_a_paste_replaces_old_scenario_including_trailing_newline(self):
        self.editor.setPlainText("\n".join(["старый сценарий"] * 19))
        self.editor.selectAll()
        self.paste(SAMPLE + "\n")
        self.assertEqual(self.editor.toPlainText(), SAMPLE)
        self.assertEqual(self.editor._excess(self.editor.toPlainText()), (0, 0))
        self.assertNotIn("старый сценарий", self.editor.toPlainText())

    def test_overlimit_paste_is_rejected_with_warning_and_old_text_preserved(self):
        warnings = []
        self.editor.limitReached.connect(warnings.append)
        self.editor.setPlainText("старая строка")
        self.editor.selectAll()
        script = "\n".join(["открой блокнот"] * 21)
        self.paste(script)
        self.assertEqual(self.editor.toPlainText(), "старая строка")
        self.assertEqual(self.editor._excess(script), (1, 0))
        self.assertEqual(warnings[-1], "lines")

    def test_tab_inserts_four_spaces_not_literal_tab(self):
        self.editor.setPlainText("команда")
        self.editor.moveCursor(QTextCursor.MoveOperation.Start)
        self.press(Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), "    команда")
        self.assertEqual(self.editor._excess(self.editor.toPlainText()), (0, 0))
        self.press(Qt.Key.Key_Backtab)
        self.assertEqual(self.editor.toPlainText(), "команда")

    def test_selected_lines_indent_unindent_and_preserve_selection(self):
        self.editor.setPlainText("первая\nвторая\nтретья")
        self.editor.selectAll()
        self.press(Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), "    первая\n    вторая\n    третья")
        self.assertTrue(self.editor.textCursor().hasSelection())
        self.press(Qt.Key.Key_Backtab)
        self.assertEqual(self.editor.toPlainText(), "первая\nвторая\nтретья")

    def test_selection_ending_at_next_line_beginning_excludes_that_line(self):
        self.editor.setPlainText("one\ntwo\nthree")
        cursor = self.editor.textCursor()
        cursor.setPosition(0)
        cursor.setPosition(len("one\n"), QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cursor)
        self.press(Qt.Key.Key_Tab)
        self.assertEqual(self.editor.toPlainText(), "    one\ntwo\nthree")

    def test_shift_tab_unindents_legacy_literal_tab_and_two_spaces(self):
        self.editor.setPlainText("\tпервый\n  второй")
        self.editor.selectAll()
        self.press(Qt.Key.Key_Backtab)
        self.assertEqual(self.editor.toPlainText(), "первый\nвторой")

    def test_indent_is_single_undo_operation(self):
        self.editor.setPlainText("one\ntwo\nthree")
        self.editor.selectAll()
        self.press(Qt.Key.Key_Tab)
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "one\ntwo\nthree")


if __name__ == "__main__":
    unittest.main()
