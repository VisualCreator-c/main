"""A visible application and the keyboard input target are separate facts."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.winctl.api import WindowInfo
from jarvisai.winctl.manager import WindowManager
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore


class VisibleWindowWorkflowTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = WorkflowStore(Path(tmp.name) / "scenarios.db")
        self.addCleanup(self.store.close)
        self.editor = WindowInfo(100, "Notepad", 300, "notepad.exe")
        self.other = WindowInfo(200, "Browser", 400, "chrome.exe", foreground=True)
        self.api = Mock(spec=["enum_windows", "get_foreground_info", "get_info", "focus", "activate_caption"])
        self.api.enum_windows.return_value = [self.editor, self.other]
        self.api.get_foreground_info.return_value = self.other
        self.api.get_info.return_value = self.editor
        self.api.focus.return_value = False
        self.api.activate_caption.return_value = False
        manager = WindowManager(self.api, sleep=lambda _: None)
        self.registry = ToolRegistry()
        self.ui = Mock()
        self.ui.element_state.return_value = ToolResult.success(exists=True)
        self.ui.invoke.return_value = ToolResult.success("invoked")
        self.keys = Mock(return_value=True)
        self.text = Mock(return_value=True)
        register_builtin(self.registry, window_manager=manager, ui_automation=self.ui,
                         keyboard_sender=self.keys, text_sender=self.text)
        self.core = JarvisCore(self.registry, lambda _: None)
        self.workflow = WorkflowService(self.store, lambda: Tier.MAX, self.core)

    def execute(self, commands):
        key = self.workflow.save("", "Проверка", commands, kind="scenario")
        with patch("jarvisai.tools.builtin.sys.platform", "win32"), patch(
            "jarvisai.tools.builtin.time.sleep"
        ), patch("jarvisai.tools.builtin._launch_windows_app", return_value=True):
            return self.workflow.run(key)

    def test_visible_window_allows_named_branch_and_scopes_its_click(self):
        result = self.execute(["открой Блокнот", "если текст Готово в окне Блокнот есть:",
                               "нажми Продолжить", "конец"])
        self.assertTrue(result.ok, result)
        self.ui.element_state.assert_called_once_with(element="Готово", window="Блокнот", control_type="text")
        self.ui.invoke.assert_called_once_with(element="Продолжить", window="Блокнот", control_type="")
        self.assertIn("фокус не подтверждён", self.store.history()[0]["steps"][0]["detail"])

    def test_raw_input_is_blocked_on_the_line_that_needs_focus(self):
        result = self.execute(["открой Блокнот", "напечатай привет"])
        self.assertFalse(result.ok)
        self.assertEqual(result.data["step_number"], 2)
        self.text.assert_not_called()
        self.keys.assert_not_called()

    def test_later_named_switch_can_establish_focus_for_input(self):
        def focus(_):
            if self.api.focus.call_count > 2:
                focused = replace(self.editor, foreground=True)
                self.api.get_foreground_info.return_value = focused
                self.api.get_info.return_value = focused
        self.api.focus.side_effect = focus
        result = self.execute(["открой Блокнот", "переключись на Блокнот", "напечатай привет"])
        self.assertTrue(result.ok, result)
        self.text.assert_called_once_with("привет")

    def test_foreign_window_with_matching_caption_does_not_unblock(self):
        self.api.enum_windows.return_value = []
        self.api.get_foreground_info.return_value = replace(self.other, title="Notepad")
        result = self.execute(["открой Блокнот", "нажми Продолжить"])
        self.assertEqual(result.data["step_number"], 1)
        self.ui.invoke.assert_not_called()

    def test_direct_open_still_requires_focus(self):
        with patch("jarvisai.tools.builtin.sys.platform", "win32"), patch("jarvisai.tools.builtin.time.sleep"):
            result = self.registry.get("app.open").handler("Блокнот")
        self.assertEqual(result.error_code, "focus_unconfirmed")
        self.assertEqual(result.data["open_window"]["hwnd"], self.editor.hwnd)

    def test_unqualified_click_after_visible_launch_is_scoped(self):
        result = self.execute(["открой Блокнот", "нажми Продолжить"])
        self.assertTrue(result.ok, result)
        self.ui.invoke.assert_called_once_with(element="Продолжить", window="notepad", control_type="")
