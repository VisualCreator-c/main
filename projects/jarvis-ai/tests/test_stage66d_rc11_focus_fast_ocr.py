"""RC11: foreground opening, renamed Cloudflare window, and faster regional OCR."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
import unittest

from jarvisai.tools.builtin import register_builtin, _launch_windows_app
from jarvisai.tools.registry import ToolRegistry
from jarvisai.winctl.api import WindowInfo
from jarvisai.winctl.manager import WindowManager
from jarvisai.workflows.tools import _process_identifies_app
from jarvisai.vision.tristate import Tri
from tests.test_stage66d_rc3_ocr_status_priority import TextStatusPriorityTests


class FakeForegroundManager:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def act(self, action, name):
        self.calls.append((action, name))
        return self.results.pop(0) if self.results else SimpleNamespace(ok=False, code="not_found")


class FocusAppTests(unittest.TestCase):
    def _registry(self):
        reg = ToolRegistry()
        return reg

    def test_already_open_cloudflare_is_focused_not_launched_again(self):
        manager = FakeForegroundManager([SimpleNamespace(ok=True, code="ok")])
        registry = self._registry()
        with patch("jarvisai.tools.builtin.sys.platform", "win32"), patch(
            "jarvisai.tools.builtin._launch_windows_app", side_effect=AssertionError("should not relaunch")
        ):
            register_builtin(registry, window_manager=manager)
            result = registry.get("app.open").handler(name="cloudflare")
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.data["foreground"])
        self.assertTrue(result.data["already_running"])
        self.assertEqual(manager.calls, [("focus", "cloudflare")])

    def test_newly_launched_cloudflare_is_focused_and_verified(self):
        manager = FakeForegroundManager([SimpleNamespace(ok=False, code="not_found"),
                                         SimpleNamespace(ok=False, code="not_found"),
                                         SimpleNamespace(ok=True, code="ok")])
        registry = self._registry()
        with patch("jarvisai.tools.builtin.sys.platform", "win32"), patch(
            "jarvisai.tools.builtin._launch_windows_app", return_value=True
        ) as launch, patch("jarvisai.tools.builtin.time.sleep"):
            register_builtin(registry, window_manager=manager)
            result = registry.get("app.open").handler(name="cloudflare")
        self.assertTrue(result.ok, result.message)
        self.assertTrue(result.data["foreground"])
        self.assertEqual(launch.call_count, 1)
        self.assertEqual(manager.calls, [("focus", "cloudflare")] * 3)

    def test_focus_denied_is_not_reported_as_success(self):
        manager = FakeForegroundManager([SimpleNamespace(ok=False, code="not_found"),
                                         SimpleNamespace(ok=False, code="focus_denied")])
        registry = self._registry()
        with patch("jarvisai.tools.builtin.sys.platform", "win32"), patch(
            "jarvisai.tools.builtin._launch_windows_app", return_value=True
        ):
            register_builtin(registry, window_manager=manager)
            result = registry.get("app.open").handler(name="cloudflare")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "focus_unconfirmed")
        self.assertTrue(result.data["launched"])

    def test_elevated_launch_does_not_skip_uac_by_focusing_old_window(self):
        manager = FakeForegroundManager([SimpleNamespace(ok=True, code="ok")])
        registry = self._registry()
        with patch("jarvisai.tools.builtin.sys.platform", "win32"), patch(
            "jarvisai.tools.builtin._launch_windows_app", return_value=True
        ) as launch:
            register_builtin(registry, window_manager=manager)
            result = registry.get("app.open").handler(name="cloudflare", elevated=True)
        self.assertTrue(result.ok)
        self.assertEqual(launch.call_count, 1)

    def test_cloudflare_one_client_process_is_identified(self):
        target = WindowManager(None).build_target("cloudflare")
        self.assertIn("Cloudflare One Client", target.title_names)
        self.assertTrue(_process_identifies_app("Cloudflare WARP.exe", "cloudflare", target))
        self.assertTrue(_process_identifies_app("Cloudflare One Client.exe", "cloudflare", target))
        self.assertFalse(_process_identifies_app("Cloudflare Tutorial.exe", "cloudflare", target))

    def test_standard_cloudflare_vendor_path_fallback(self):
        with patch("jarvisai.tools.builtin.sys.platform", "win32"), patch(
            "jarvisai.apps.runtime.default_app_launcher"
        ) as launcher_factory, patch(
            "jarvisai.tools.builtin._find_registered_app_path", return_value=None
        ), patch("jarvisai.tools.builtin._find_start_menu_shortcut", return_value=None), patch(
            "jarvisai.tools.builtin._launch_executable", return_value=True
        ) as launch, patch("jarvisai.tools.builtin.Path.is_file", autospec=True) as exists:
            exists.side_effect = lambda obj: str(obj).replace("/", chr(92)).casefold().endswith(
                "cloudflare\\cloudflare warp\\cloudflare warp.exe")
            launcher_factory.return_value.launch.return_value = SimpleNamespace(status="not_found", code="")
            self.assertTrue(_launch_windows_app("cloudflare"))
            self.assertTrue(any("Cloudflare WARP.exe" in str(call.args[0]) for call in launch.call_args_list))

    def test_window_manager_finds_renamed_cloudflare_window(self):
        window = WindowInfo(hwnd=81, title="Cloudflare One Client", pid=123,
                            process="cloudflare warp.exe", exe_path=r"C:\Program Files\Cloudflare\Cloudflare WARP\Cloudflare WARP.exe")
        api = SimpleNamespace(enum_windows=lambda: [window], get_info=lambda hwnd: window)
        manager = WindowManager(api)
        self.assertEqual(manager.list_windows("cloudflare"), [window])


class FastRegionalTests(unittest.TestCase):
    def test_first_frame_region_finds_status_without_waiting_for_second(self):
        runner = TextStatusPriorityTests()
        with patch("jarvisai.vision.visible_text._regional_pngs", return_value=iter((b"right",))):
            result, captures, reads = runner.observe([
                ["CONNECTEO"], ["Servers"], ["Test ping"], ["CONNECTED"]
            ])
        self.assertEqual(result.state, Tri.TRUE)
        self.assertEqual(result.reason, "positive_region")
        self.assertEqual(captures, 1)
        self.assertEqual(reads, 4)

    def test_conflicting_status_in_region_remains_unknown(self):
        runner = TextStatusPriorityTests()
        with patch("jarvisai.vision.visible_text._regional_pngs", return_value=iter((b"right",))):
            result, captures, _ = runner.observe([
                ["CONNECTED", "DISCONNECTED"], ["Test ping"], ["Servers"], ["CONNECTED"]
            ])
        self.assertEqual(result.state, Tri.UNKNOWN)
        self.assertEqual(captures, 1)


if __name__ == "__main__":
    unittest.main()
