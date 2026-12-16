import os
import importlib.util
import sys
from pathlib import Path
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Interactive widget tests require genuine Qt event delivery. The repository's
# fake Qt intentionally stubs signals/geometry; running click integration
# assertions against it produces false failures (and hides real regressions).
_qt_module = sys.modules.get("PySide6")
if _qt_module is not None:
    REAL_QT = bool(getattr(_qt_module, "__version__", ""))
else:
    try:
        REAL_QT = importlib.util.find_spec("PySide6") is not None
    except (ImportError, ValueError):
        REAL_QT = False
if not REAL_QT and "PySide6" not in sys.modules:
    from tests import fake_qt
    fake_qt.install()


from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QCoreApplication
from jarvisai.agent.core import JarvisCore
from jarvisai.agent.runner import CoreRunner
from jarvisai.core.types import Risk, ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.registry import ToolRegistry, ToolSpec
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.pages.macros_page import MacrosPage
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore
from jarvisai.ui.voice_bridge import MainThreadPoster
from tests.qt_cleanup import dispose_window


@unittest.skipUnless(REAL_QT, "Qt widget integration requires real PySide6, not fake_qt")
class WorkflowUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.plan = Tier.PRO
        self.calls = []
        reg = ToolRegistry()
        reg.register(ToolSpec("system.time", "time", (), Risk.SAFE,
                             lambda: self.calls.append("time") or ToolResult.success("time")))
        self.core = JarvisCore(reg, lambda _: Channel.UI)
        self.store = WorkflowStore(Path(self.tmp.name) / "workflows.db")
        self.addCleanup(self.store.close)
        self.service = WorkflowService(self.store, lambda: self.plan, self.core)
        self.core.workflows = self.service
        self.poster = MainThreadPoster(self.app)
        self.runner = CoreRunner(self.core, self.poster.post)
        self.addCleanup(self.runner.shutdown)
        self.page = MacrosPage(QtTranslator())
        self.addCleanup(dispose_window, self.page)
        self.page.attach(self.service, self.runner, self.service.cancel)
        self.page.show()
        self.app.processEvents()

    def test_create_reorder_edit_run_and_delete_from_ui(self):
        page = self.page
        page.name.setText("Тест")
        page.commands.setPlainText("сколько времени\nсколько времени")
        page.save_button.click()
        self.assertEqual(len(self.store.workflows()), 1, page.status.text())
        page.run_button.click()
        deadline = time.monotonic() + 3
        while page._busy and time.monotonic() < deadline:
            QCoreApplication.processEvents()
        self.assertFalse(page._busy)
        self.assertEqual(self.calls, ["time", "time"])
        self.assertEqual(self.store.history()[0]["status"], "success")
        page.refresh()
        page.list.setCurrentRow(0)
        page.name.setText("Новый")
        page.save_button.click()
        self.assertEqual(self.store.workflows()[0]["name"], "Новый")
        page.delete_button.click()
        self.assertEqual(self.store.workflows(), [])

    def test_memory_ui_and_downgrade_clear_values_and_controls(self):
        page = self.page
        page.key.setText("любимый редактор")
        page.value.setText("vscode")
        page.remember_button.click()
        self.assertEqual(len(self.store.preferences()), 1, page.status.text())
        self.plan = Tier.FREE
        page.refresh()
        self.assertFalse(page.save_button.isEnabled())
        self.assertFalse(page.run_button.isEnabled())
        self.assertFalse(page.remember_button.isEnabled())
        self.assertEqual(page.memory_table.rowCount(), 0)
        self.assertEqual(page.value.text(), "")
        self.plan = Tier.MAX
        page.refresh()
        self.assertEqual(page.memory_table.rowCount(), 1)

    def test_workspace_navigation_and_page_guard(self):
        from jarvisai.ui.main_window import MainWindow
        from jarvisai.settings.schema import AppSettings, SettingsStore
        win = MainWindow(AppSettings(), SettingsStore(Path(self.tmp.name) / "s.json"))
        self.addCleanup(dispose_window, win)
        win.attach_workflows(self.service, self.runner, self.service.cancel)
        win.set_entitlement_plan(Tier.PRO)
        self.assertEqual(len(win.sidebar._buttons), 5)
        self.assertFalse(win.sidebar._buttons[4].isHidden())
        page = win.settings_page
        next(button for button in page._section_buttons.buttons()
             if button.text() == page._tr.t("settings.section.ai")).click()
        self.assertFalse(page.workflow_memory_card.isHidden())
        win.sidebar._buttons[4].click()
        self.assertIs(win.stack.currentWidget(), win.macros_page)
        self.assertTrue(win.sidebar._buttons[4].isChecked())
        win.macros_page.back_button.click()
        self.assertIs(win.stack.currentWidget(), win.workspace)
        self.assertFalse(win.sidebar._buttons[4].isChecked())
        win.sidebar._buttons[4].click()
        win.set_entitlement_plan(Tier.FREE)
        self.assertFalse(win.sidebar._buttons[4].isHidden())
        self.assertTrue(win.settings_page.workflow_memory_card.isHidden())
        self.assertEqual(win.stack.currentIndex(), 0)
        win._on_page(4)
        self.assertEqual(win.stack.currentIndex(), 3)

    def test_condition_insert_uses_only_available_lines(self):
        self.plan = Tier.MAX
        self.page.refresh()
        page = self.page
        page.workflow_kind.setCurrentIndex(page.workflow_kind.findData("scenario"))
        existing = ["открой блокнот"] * 66
        page.commands.setPlainText("\n".join(existing))
        page.condition_target.setText("Chrome")
        page.condition_button.click()
        lines = page.commands.toPlainText().splitlines()
        self.assertEqual(lines[:66], existing)
        self.assertEqual(len(lines), 69)  # 66 original + 3 conditional lines (not 5).
        self.assertEqual(lines[66], "если Chrome открыт:")
        self.assertEqual(lines[68], "конец")
        self.assertNotIn("иначе:", lines)

    def test_condition_insert_reports_real_available_line_count(self):
        self.plan = Tier.MAX
        self.page.refresh()
        page = self.page
        page.workflow_kind.setCurrentIndex(page.workflow_kind.findData("scenario"))
        existing = "\n".join(["открой блокнот"] * 68)
        page.commands.setPlainText(existing)
        page.condition_target.setText("Chrome")
        page.condition_button.click()
        self.assertEqual(page.commands.toPlainText(), existing)
        self.assertIn("свободно 2", page.status.text())

    def test_condition_insert_rejects_overlong_target_without_touching_editor(self):
        self.plan = Tier.MAX
        self.page.refresh()
        page = self.page
        page.workflow_kind.setCurrentIndex(page.workflow_kind.findData("scenario"))
        page.commands.setPlainText("открой блокнот")
        page.condition_target.setText("п" * 251)
        page.condition_button.click()
        self.assertEqual(page.commands.toPlainText(), "открой блокнот")
        self.assertIn("250 символов", page.status.text())

    def test_scenario_editor_and_separate_memory_and_history(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QDialog, QTabWidget
        from jarvisai.ui.main_window import MainWindow
        from jarvisai.settings.schema import AppSettings, SettingsStore

        win = MainWindow(AppSettings(), SettingsStore(Path(self.tmp.name) / "s.json"))
        self.addCleanup(dispose_window, win)
        win.attach_workflows(self.service, self.runner, self.service.cancel)
        win.set_entitlement_plan(Tier.PRO)
        page = win.macros_page
        win.sidebar._buttons[4].click()
        page.workflow_kind.setCurrentIndex(1)
        page.condition_target.setText("Chrome")
        page.condition_button.click()
        self.assertIn("если Chrome открыт:", page.commands.toPlainText())
        self.assertTrue(page.memory_panel.isHidden())
        self.assertTrue(page.history_panel.isHidden())

        def inspect_memory(dialog):
            self.assertIs(page.memory_panel.parentWidget(), dialog)
            self.assertFalse(page.memory_panel.isHidden())
            return 0

        with patch.object(QDialog, "exec", inspect_memory):
            win.settings_page.workflow_memory_button.click()
        self.assertIs(page.memory_panel.parentWidget(), page)

        def inspect_log(dialog):
            tabs = dialog.findChild(QTabWidget)
            self.assertEqual(tabs.count(), 2)
            self.assertIs(tabs.widget(1), page.history_panel)
            return 0

        with patch.object(QDialog, "exec", inspect_log):
            win._show_log()
        self.assertIs(page.history_panel.parentWidget(), page)

@unittest.skipUnless(REAL_QT, "Qt widget integration requires real PySide6, not fake_qt")
class WorkflowUiKindLimitsTests(unittest.TestCase):
    """The same existing editor changes quota when the kind or tier changes."""
    setUp = WorkflowUiTests.setUp

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_switch_between_macro_and_scenario(self):
        page = self.page
        self.assertEqual(page.commands.max_lines, 70)
        self.assertTrue(page.usage.text().endswith("/ 70"))
        page.workflow_kind.setCurrentIndex(page.workflow_kind.findData("scenario"))
        self.assertEqual(page.commands.max_lines, 70)
        self.assertTrue(page.usage.text().endswith("/ 70"))
        page.workflow_kind.setCurrentIndex(page.workflow_kind.findData("macro"))
        self.assertEqual(page.commands.max_lines, 70)
        self.plan = Tier.MAX
        page.refresh()
        self.assertEqual(page.commands.max_lines, 70)
        self.assertTrue(page.usage.text().endswith("/ 70"))
        page.workflow_kind.setCurrentIndex(page.workflow_kind.findData("scenario"))
        self.assertEqual(page.commands.max_lines, 70)
        self.assertTrue(page.usage.text().endswith("/ 70"))

    def test_downgrade_does_not_erase_scenario(self):
        self.plan = Tier.MAX
        self.page.refresh()
        self.page.workflow_kind.setCurrentIndex(self.page.workflow_kind.findData("scenario"))
        text = "\n".join(["сколько времени"] * 69 + ["а" * 220])
        self.page.commands.setPlainText(text)
        self.plan = Tier.PRO
        self.page.refresh()
        self.assertEqual(self.page.commands.max_lines, 70)
        self.assertEqual(self.page.commands.toPlainText(), text)
