"""Regression: QPushButton.clicked(False) must not become workflow start_line=False."""
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.registry import ToolRegistry
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore


class WorkflowStartLineValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.core = JarvisCore(ToolRegistry(), lambda _: Channel.UI)
        self.store = WorkflowStore(Path(self.tmp.name) / "workflows.db")
        self.addCleanup(self.store.close)
        self.service = WorkflowService(self.store, lambda: Tier.MAX, self.core)
        self.core.workflows = self.service
        self.workflow_id = self.service.save("", "Проверка строки", ["пропусти"] * 3,
                                             kind="scenario")

    def test_qt_boolean_values_are_not_source_line_numbers(self):
        for invalid in (False, True, 0, -1, "1", 1.0):
            with self.subTest(invalid=invalid):
                result = self.service.run(self.workflow_id, start_line=invalid)
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, "invalid_args")
        self.assertEqual(self.store.history(), [])

    def test_default_and_explicit_lines_still_run(self):
        first = self.service.run(self.workflow_id)
        self.assertTrue(first.ok, first.message)
        second = self.service.run(self.workflow_id, start_line=2)
        self.assertTrue(second.ok, second.message)
        self.assertEqual([s["status"] for s in self.store.history()[0]["steps"]],
                         ["skipped", "success", "success"])

    def test_button_signal_is_not_bound_to_optional_line_argument(self):
        code = (Path(__file__).resolve().parents[1]
                / "src/jarvisai/ui/pages/macros_page.py").read_text(encoding="utf-8")
        self.assertIn('lambda _checked=False: self.run(start_line=1)', code)
        self.assertNotIn('self._button(bar, "run", self.run)', code)


@unittest.skipUnless(importlib.util.find_spec("PySide6") is not None,
                     "PySide6 is unavailable in this environment")
class QtButtonClickWorkflowTests(unittest.TestCase):
    def test_real_button_click_runs_first_line(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QCoreApplication
        from jarvisai.agent.runner import CoreRunner
        from jarvisai.ui.pages.macros_page import MacrosPage
        from jarvisai.ui.qt_i18n import QtTranslator

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            core = JarvisCore(ToolRegistry(), lambda _: Channel.UI)
            store = WorkflowStore(Path(tmp) / "workflow.db")
            service = WorkflowService(store, lambda: Tier.MAX, core)
            core.workflows = service
            runner = CoreRunner(core, lambda action: action())
            page = MacrosPage(QtTranslator())
            try:
                page.attach(service, runner, service.cancel)
                page.name.setText("Проверка GUI")
                page.workflow_kind.setCurrentIndex(page.workflow_kind.findData("scenario"))
                page.commands.setPlainText("пропусти\nпропусти\nпропусти")
                page.save_button.click()
                page.run_button.click()  # Qt emits clicked(False)
                deadline = time.monotonic() + 3
                while page._busy and time.monotonic() < deadline:
                    QCoreApplication.processEvents()
                    time.sleep(0.01)
                self.assertFalse(page._busy)
                self.assertTrue(store.history(), page.status.text())
                self.assertEqual(store.history()[0]["status"], "success", page.status.text())
                self.assertEqual(len(store.history()[0]["steps"]), 3)
            finally:
                page._timer.stop()
                page.close()
                runner.shutdown()
                store.close()


if __name__ == "__main__":
    unittest.main()
