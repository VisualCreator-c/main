"""RC10 regression: hard editing quotas without losing valid clipboard pastes."""
from __future__ import annotations

import importlib.util
import os
import unittest

from jarvisai.licensing.tiers import Tier
from jarvisai.workflows.limits import (
    editor_excess, max_workflow_chars, max_workflow_lines,
    quota_worsens, validate_workflow_lines,
)


class HardQuotaLogicTests(unittest.TestCase):
    def test_current_tariff_quotas(self):
        for tier, macro, scenario, chars in (
            (Tier.PRO, 70, 70, 200), (Tier.MAX, 70, 70, 250),
        ):
            with self.subTest(tier=tier):
                self.assertEqual(max_workflow_lines(tier, "macro"), macro)
                self.assertEqual(max_workflow_lines(tier, "scenario"), scenario)
                self.assertEqual(max_workflow_chars(tier), chars)

    def test_physical_count_includes_clipboard_trailing_newline(self):
        for cap, chars in ((10, 180), (15, 180), (20, 250), (25, 250)):
            original = "старое"
            proposed = "\n".join(["команда"] * cap)
            with self.subTest(cap=cap):
                self.assertFalse(quota_worsens(original, proposed, cap, chars))
                self.assertEqual(editor_excess(proposed, cap, chars), (0, 0))
                self.assertTrue(quota_worsens(original, proposed + "\n", cap, chars))

    def test_thousand_command_paste_worsens_limit(self):
        huge = "\n".join(["команда"] * 1000)
        for cap in (10, 15, 20, 25):
            self.assertTrue(quota_worsens("старый сценарий", huge, cap, 60))
            self.assertEqual(editor_excess(huge, cap, 60)[0], 1000-cap)

    def test_blank_lines_count_towards_physical_limit(self):
        text = "\n".join(["команда", "", "команда"])
        self.assertFalse(quota_worsens("", text, 3, 60))
        self.assertTrue(quota_worsens("", text + "\n", 3, 60))

    def test_overlong_nonspace_limit_is_not_bypassed_by_spaces(self):
        for cap in (180, 250):
            acceptable = "а " * cap
            self.assertFalse(quota_worsens("", acceptable, 20, cap))
            self.assertTrue(quota_worsens("", acceptable + "а", 20, cap))

    def test_legacy_overquota_can_be_repaired_without_erasing(self):
        before = "\n".join(["команда"] * 25)
        self.assertFalse(quota_worsens(before, "\n".join(["команда"] * 20), 20, 60))
        self.assertFalse(quota_worsens(before, before.replace("команда", "действие"), 20, 60))
        self.assertTrue(quota_worsens(before, before + "\nкоманда", 20, 60))

    def test_service_still_validates_overquota_even_if_gui_is_bypassed(self):
        for tier, kind, cap in (
            (Tier.PRO, "macro", 70), (Tier.PRO, "scenario", 70),
            (Tier.MAX, "macro", 70), (Tier.MAX, "scenario", 70),
        ):
            with self.subTest(tier=tier, kind=kind):
                validate_workflow_lines(["команда"] * cap, tier, kind)
                with self.assertRaises(ValueError):
                    validate_workflow_lines(["команда"] * (cap+1), tier, kind)


REAL_QT = importlib.util.find_spec("PySide6") is not None
if REAL_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QMimeData, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QApplication
    from jarvisai.ui.pages.workflow_editor import WorkflowEditor


@unittest.skipUnless(REAL_QT, "Real PySide6 unavailable in this environment")
class QtHardQuotaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.editor = WorkflowEditor()
        self.editor.set_limits(20, 250)
        self.warnings = []
        self.editor.limitReached.connect(self.warnings.append)
        self.addCleanup(self.editor.close)

    def paste(self, text):
        mime = QMimeData()
        mime.setText(text)
        self.editor.insertFromMimeData(mime)

    def test_1000_lines_rejected_without_truncation_or_misleading_success(self):
        self.editor.setPlainText("старый сценарий")
        self.editor.selectAll()
        self.paste("\n".join(["команда"] * 1000))
        self.assertEqual(self.editor.toPlainText(), "старый сценарий")
        self.assertEqual(self.warnings[-1], "lines")

    def test_twenty_commands_with_trailing_newline_replaces_old(self):
        self.editor.setPlainText("старый сценарий")
        self.editor.selectAll()
        script = "\n".join(["команда"] * 20) + "\n"
        self.paste(script)
        self.assertEqual(self.editor.toPlainText(), script.rstrip("\n"))
        self.assertFalse(self.warnings)

    def test_editor_refreshes_limits_when_given_distinct_values(self):
        self.editor.set_limits(10, 180)
        self.paste("\n".join(["строка"] * 11))
        self.assertEqual(self.editor.toPlainText(), "")
        self.editor.set_limits(15, 180)
        self.paste("\n".join(["строка"] * 15))
        self.assertEqual(len(self.editor.toPlainText().splitlines()), 15)

    def test_overlong_characters_rejected_with_warning(self):
        self.paste("А" * 251)
        self.assertEqual(self.editor.toPlainText(), "")
        self.assertEqual(self.warnings[-1], "chars")

    def test_typing_twenty_first_command_is_denied(self):
        self.editor.setPlainText("\n".join(["строка"] * 20))
        self.editor.moveCursor(QTextCursor.MoveOperation.End)
        self.editor.insertPlainText("\nстрока")
        self.assertEqual(len([s for s in self.editor.toPlainText().splitlines() if s.strip()]), 20)

    def test_enter_cannot_create_an_empty_row_past_the_limit(self):
        for cap in (10, 15, 20, 25):
            with self.subTest(cap=cap):
                self.editor.set_limits(cap)
                original = "\n".join(["строка"] * (cap - 1)) + "\n"
                self.editor.setPlainText(original)
                self.editor.moveCursor(QTextCursor.MoveOperation.End)
                QTest.keyClick(self.editor, Qt.Key.Key_Return)
                self.assertEqual(self.editor.blockCount(), cap)
                self.assertEqual(self.editor.toPlainText(), original)
                self.assertEqual(self.warnings[-1], "lines")

    def test_pasted_internal_blank_rows_cannot_exceed_physical_quota(self):
        self.paste("one" + "\n" * 20 + "two")
        self.assertEqual(self.editor.toPlainText(), "")
        self.assertEqual(self.warnings[-1], "lines")

    def test_unicode_prefix_uses_qt_utf16_positions(self):
        self.editor.setPlainText("🙂\nстарое")
        self.editor.selectAll()
        self.paste("🙂\nновое")
        self.assertEqual(self.editor.toPlainText(), "🙂\nновое")

    def test_downshifted_existing_overlimit_workflow_can_be_corrected(self):
        self.editor.set_limits(10, 180)
        self.editor.setPlainText("\n".join(["строка"] * 20))
        self.editor.selectAll()
        self.paste("\n".join(["строка"] * 10))
        self.assertEqual(len(self.editor.toPlainText().splitlines()), 10)


if __name__ == "__main__":
    unittest.main()
