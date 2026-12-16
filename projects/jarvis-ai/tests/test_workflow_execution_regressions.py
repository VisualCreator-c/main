"""Regression tests for foreground handoffs and arbitrary workflow actions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import Risk, ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry, ToolSpec
from jarvisai.winctl.api import WindowInfo
from jarvisai.winctl.manager import WindowManager
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore


class ForegroundHandoffTests(TestCase):
    def setUp(self):
        self.main = WindowInfo(100, "Sample Viewer", 500, "viewer.exe", minimized=True)
        self.popup = WindowInfo(200, "Sample Viewer", 501, "viewer.exe", foreground=True)
        self.api = Mock(spec=["enum_windows", "get_info", "get_foreground_info", "focus"])
        self.api.enum_windows.return_value = [self.main]
        self.api.get_info.return_value = self.main
        self.api.get_foreground_info.return_value = self.popup
        self.catalog = Mock()
        self.catalog.resolve_loaded.return_value.status = "found"
        self.catalog.resolve_loaded.return_value.entry.name = "Sample Viewer"
        self.catalog.resolve_loaded.return_value.entry.process_names = ("viewer.exe",)
        self.manager = WindowManager(self.api, catalog=self.catalog, sleep=lambda _: None)

    def test_foreground_wins_when_selected_window_is_minimized(self):
        result = self.manager.act("focus", "Sample Viewer")
        self.assertTrue(result.ok)
        self.api.focus.assert_not_called()

    def test_foreground_known_to_system_but_filtered_out_of_enum(self):
        self.api.enum_windows.return_value = []
        result = self.manager.act("focus", "Sample Viewer")
        self.assertEqual((result.ok, result.code), (True, "already"))
        self.assertEqual(self.manager.list_windows("Sample Viewer"), [self.popup])
        self.api.focus.assert_not_called()

    def test_window_may_recreate_its_handle_during_activation(self):
        self.api.get_foreground_info.side_effect = [None, self.popup]
        self.api.get_info.side_effect = [self.main, None]
        result = self.manager.act("focus", "Sample Viewer")
        self.assertTrue(result.ok)
        self.api.focus.assert_called_once_with(self.main.hwnd)

    def test_same_title_in_an_unrelated_process_does_not_confirm(self):
        self.api.enum_windows.return_value = []
        self.api.get_foreground_info.return_value = WindowInfo(
            200, "Sample Viewer", 501, "browser.exe", foreground=True)
        self.assertEqual(self.manager.act("focus", "Sample Viewer").code, "not_found")

    def test_last_verified_foreground_prevents_false_launch_failure(self):
        manager = Mock(spec=WindowManager)
        manager.act.return_value.ok = False
        manager.act.return_value.code = "focus_denied"
        manager.foreground_window.return_value = self.popup
        registry = ToolRegistry()
        with patch("jarvisai.tools.builtin.time.sleep"), patch("jarvisai.tools.builtin._launch_windows_app") as launch:
            register_builtin(registry, window_manager=manager)
            result = registry.get("app.open").handler("Sample Viewer")
        self.assertTrue(result.ok, result)
        launch.assert_not_called()


class BrowserInputTests(TestCase):
    def test_named_browser_tab_navigation_stops_if_the_window_changes(self):
        first = WindowInfo(1, "Start", 500, "chrome.exe", foreground=True)
        other = WindowInfo(2, "Other window", 500, "chrome.exe", foreground=True)
        manager = Mock(spec=WindowManager)
        manager.foreground_window.return_value = first

        def send_keys(_keys):
            manager.foreground_window.return_value = other
            return True

        typed = Mock(return_value=True)
        registry = ToolRegistry()
        register_builtin(registry, window_manager=manager, browser_check=lambda: True,
                         keyboard_sender=send_keys, text_sender=typed)
        result = registry.get("browser.navigate_url").handler("https://example.com", "chrome")
        self.assertEqual(result.error_code, "focus_denied")
        typed.assert_not_called()


class ScenarioExecutionTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = WorkflowStore(Path(tmp.name) / "workflows.db")
        self.addCleanup(self.store.close)
        self.ui = Mock()
        self.ui.element_state.return_value = ToolResult.success(exists=True)
        self.ui.invoke.return_value = ToolResult.success("clicked")
        self.launch = Mock(return_value=True)
        self.opener = Mock(return_value=True)
        registry = ToolRegistry()
        register_builtin(registry, ui_automation=self.ui, app_launcher=self.launch, opener=self.opener)
        self.core = JarvisCore(registry, lambda _: None)
        self.service = WorkflowService(self.store, lambda: Tier.MAX, self.core)
        self.core.workflows = self.service

    def run_scenario(self, commands, **kwargs):
        ident = self.service.save("", "Тест", commands, kind="scenario")
        return self.service.run(ident, **kwargs)

    def test_branch_targets_its_window_and_reports_original_source_number(self):
        self.ui.invoke.return_value = ToolResult.failure("not_supported", "кнопка недоступна")
        commands = ["если текст Готово в окне Редактор есть:", "пропусти",
                    "иначе:", "пропусти", "конец",
                    "если текст Готово в окне Просмотр есть:", "нажми Продолжить", "конец"]
        result = self.run_scenario(commands)
        self.assertFalse(result.ok)
        self.assertEqual(result.data["step_number"], 7)
        self.assertIn("Шаг 7 из 8", result.message)
        self.ui.invoke.assert_called_once_with(element="Продолжить", window="Просмотр", control_type="")
        steps = self.store.history()[0]["steps"]
        self.assertEqual([s["source_line"] for s in steps], [1, 2, 4, 6, 7])
        self.assertEqual(steps[-1]["status"], "failed")

    def test_named_launch_overrides_inherited_window_inside_branch(self):
        result = self.run_scenario([
            "если текст Готово в окне Просмотр есть:",
            "открой блокнот", "нажми Продолжить", "конец",
        ])
        self.assertTrue(result.ok, result)
        self.ui.invoke.assert_called_once_with(element="Продолжить", window="notepad", control_type="")

    def test_false_and_unknown_take_different_paths(self):
        commands = ["если текст Готово в окне Просмотр есть:",
                    "нажми Вперёд", "иначе:", "нажми Старт", "конец"]
        self.ui.element_state.return_value = ToolResult.failure("not_found", "Окно ещё не появилось.")
        with patch.object(self.service._cancel, "wait"):
            result = self.run_scenario(commands)
        self.assertFalse(result.ok)
        self.assertEqual(result.data["step_number"], 1)
        self.ui.invoke.assert_not_called()
        self.ui.element_state.reset_mock(side_effect=True)
        self.ui.element_state.side_effect = [ToolResult.failure("not_found"), ToolResult.success(exists=False)]
        saved = self.store.workflows()[0]
        with patch.object(self.service._cancel, "wait"):
            result = self.service.run(saved["id"])
        self.assertTrue(result.ok)
        self.ui.invoke.assert_called_once_with(element="Старт", window="Просмотр", control_type="")

    def test_multistep_command_passes_actual_result_to_next_tool(self):
        self.core.registry.register(ToolSpec("window.active_info", "current window", (), Risk.SAFE,
                                             lambda: ToolResult.success(title="Sample Viewer")))
        result = self.run_scenario(["сколько времени", "что это за программа"])
        self.assertTrue(result.ok, result)
        self.assertIn("Sample+Viewer", self.opener.call_args.args[0])
        self.assertEqual([s["source_line"] for s in self.store.history()[0]["steps"]], [1, 2, 2])

    def test_cancel_during_wait_is_terminal_and_keeps_real_line(self):
        def cancel_on_wait(_delay):
            self.service.cancel()

        with patch.object(self.service._cancel, "wait", side_effect=cancel_on_wait):
            result = self.run_scenario(["сколько времени", "жди 1 сек", "открой блокнот"])
        self.assertEqual(result.error_code, "cancelled")
        self.assertEqual(result.data["step_number"], 2)
        history = self.store.history()[0]
        self.assertEqual(history["status"], "cancelled")
        self.assertEqual([s["status"] for s in history["steps"]], ["success", "cancelled", "skipped"])
        self.launch.assert_not_called()
