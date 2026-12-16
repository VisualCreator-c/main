"""The final observation of a named window decides both success and diagnostics."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch

from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.ui_automation.windows import WindowsUIAutomation
from jarvisai.winctl.api import WindowInfo
from jarvisai.winctl.manager import WindowManager, WindowOpResult


class ActivationSnapshotTests(TestCase):
    def setUp(self):
        self.popup = WindowInfo(200, "Sample Viewer", 501, "viewer.exe", foreground=True)
        self.api = Mock(spec=["enum_windows", "get_foreground_info"])
        self.api.enum_windows.return_value = []
        self.catalog = Mock()
        self.catalog.resolve_loaded.return_value.status = "found"
        self.catalog.resolve_loaded.return_value.entry.name = "Sample Viewer"
        self.catalog.resolve_loaded.return_value.entry.process_names = ("viewer.exe",)
        self.manager = WindowManager(self.api, catalog=self.catalog, sleep=lambda _: None)
        self.registry = ToolRegistry()
        register_builtin(self.registry, window_manager=self.manager)

    def open_app(self):
        with patch("jarvisai.tools.builtin.sys.platform", "win32"), patch(
            "jarvisai.tools.builtin.time.sleep"
        ), patch("jarvisai.tools.builtin._launch_windows_app", return_value=True) as launch:
            result = self.registry.get("app.open").handler("Sample Viewer")
        return result, launch

    def test_window_becomes_active_when_failure_details_would_have_been_read(self):
        # First checks miss the new window. On RC19 the second snapshot was
        # used only for the message, even though that snapshot proved success.
        self.api.get_foreground_info.return_value = self.popup
        missing = WindowOpResult(False, "focus", "not_found")
        denied = WindowOpResult(False, "focus", "focus_denied")
        with patch.object(self.manager, "act", side_effect=[missing, denied, denied]), patch.object(
            self.manager, "foreground_window", return_value=None
        ):
            result, launch = self.open_app()
        self.assertTrue(result.ok, result)
        self.assertTrue(result.data["foreground"])
        launch.assert_called_once_with("sample viewer")

    def test_diagnostic_cannot_confirm_foreign_executable_with_identical_title(self):
        wrong = replace(self.popup, process="browser.exe")
        self.api.get_foreground_info.return_value = wrong
        result, _ = self.open_app()
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "focus_unconfirmed")
        self.assertEqual(result.data["active_pid"], wrong.pid)
        self.assertEqual(result.data["active_hwnd"], wrong.hwnd)
        self.assertEqual(result.data["active_process"], "browser.exe")

    def test_already_running_result_uses_same_final_observation(self):
        self.api.get_foreground_info.return_value = self.popup
        denied = WindowOpResult(False, "focus", "focus_denied")
        with patch.object(self.manager, "act", return_value=denied):
            result, launch = self.open_app()
        self.assertTrue(result.ok)
        self.assertTrue(result.data["already_running"])
        launch.assert_not_called()

    def test_known_application_surface_can_have_a_different_title(self):
        self.catalog.resolve_loaded.return_value.status = "not_found"
        old = WindowInfo(100, "Блокнот", 500, "notepad.exe", minimized=True)
        new = replace(self.popup, title="Save as", process="notepad.exe")
        self.api.enum_windows.return_value = [old]
        self.api.get_foreground_info.return_value = new
        result = self.manager.act("focus", "Блокнот")
        self.assertEqual((result.ok, result.title), (True, "Save as"))

    def test_explicit_document_title_is_not_substituted(self):
        chosen = WindowInfo(100, "Draft Contract", 501, "viewer.exe")
        self.assertIsNone(self.manager.match_foreground("Draft Contract", self.popup, chosen=chosen))

    def test_named_uia_uses_verified_native_handle_before_scanning_desktop(self):
        automation = Mock()
        control = automation.ControlFromHandle.return_value
        control.Name = "Блокнот"
        control.ProcessId = 500
        control.NativeWindowHandle = 100
        self.api.get_foreground_info.return_value = WindowInfo(
            100, "Блокнот", 500, "notepad.exe", foreground=True)
        backend = WindowsUIAutomation(automation, window_manager=self.manager)
        with patch("jarvisai.ui_automation.windows.sys.platform", "win32"):
            self.assertIs(backend._window("Блокнот"), control)
        automation.GetRootControl.assert_not_called()
