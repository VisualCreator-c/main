"""Regression tests for Stage 5.0.2 app launching, UAC, wake tuning and browser close scope.

All launch/input operations use injected callbacks. These tests never start apps,
open URLs, send real keyboard events, or access Windows hardware.
"""
from __future__ import annotations

import unittest
from pathlib import Path
import os
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvisai.agent.nlu import default_nlu
from jarvisai.agent.responder import Responder
from jarvisai.core.types import Intent, ToolResult
from jarvisai.tools import builtin
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.registry import ToolRegistry
from jarvisai.voice import wake
from jarvisai.voice.pipeline import PREROLL_FRAMES, WAKE_START_FRAMES, WAKE_VAD_BONUS


class AppRoutingTests(unittest.TestCase):
    def test_requested_desktop_apps_route_to_app_open(self):
        cases = {
            "открой ChatGPT": "chatgpt",
            "открой ChatGPT Desktop": "chatgpt",
            "открой Claude": "claude",
            "открой Claude AI": "claude",
            "открой Happ": "happ",
            "открой Happ VPN": "happ",
            "открой Cloudflare": "cloudflare",
            "открой Cloudflare WARP": "cloudflare",
            "открой Cloudeflare": "cloudflare",
            "открой клаудфлер": "cloudflare",
            "открой Minecraft Launcher": "minecraft_launcher",
            "открой командную строку": "cmd",
            "открой CMD": "cmd",
            "открой PowerShell": "powershell",
            "открой PowerShell 7": "powershell",
            "открой Windows Terminal": "terminal",
        }
        for phrase, app in cases.items():
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                self.assertEqual(intent.name, "app.open")
                self.assertEqual(intent.slots.get("app"), app)
                self.assertFalse(intent.slots.get("elevated", False))

    def test_admin_suffix_is_separate_boolean_not_part_of_app_name(self):
        for phrase in ("открой PowerShell от имени администратора",
                       "запусти cmd с правами администратора",
                       "open PowerShell as administrator"):
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                self.assertEqual(intent.name, "app.open")
                self.assertIn(intent.slots.get("app"), {"cmd", "powershell"})
                self.assertTrue(intent.slots.get("elevated"))

    def test_cmd_and_powershell_open_in_separate_persistent_consoles(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            cmd = root / "System32" / "cmd.exe"
            ps = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            cmd.parent.mkdir(parents=True)
            ps.parent.mkdir(parents=True)
            cmd.touch()
            ps.touch()
            calls = []
            with patch.object(builtin.sys, "platform", "win32"), \
                 patch.dict(os.environ, {"SystemRoot": str(root)}), \
                 patch.object(builtin.shutil, "which", return_value=None):
                fake_popen = lambda argv, **kw: calls.append((argv, kw))
                self.assertTrue(builtin._launch_windows_app("cmd", popen=fake_popen))
                self.assertTrue(builtin._launch_windows_app("powershell", popen=fake_popen))
            self.assertEqual(calls[0][0], [str(cmd), "/K"])
            self.assertEqual(calls[1][0], [str(ps), "-NoExit", "-NoLogo"])
            self.assertEqual(calls[0][1].get("creationflags"), 0x10)
            self.assertEqual(calls[1][1].get("creationflags"), 0x10)

    def test_elevated_launch_uses_explicit_uac_adapter_and_reports_result(self):
        registry = ToolRegistry()
        calls = []
        register_builtin(registry, elevated_app_launcher=lambda app: calls.append(app) or True)
        result = registry.get("app.open").handler(name="powershell", elevated=True)
        self.assertTrue(result.ok)
        self.assertTrue(result.data.get("elevated"))
        self.assertEqual(calls, ["powershell"])

        denied_registry = ToolRegistry()
        register_builtin(denied_registry, elevated_app_launcher=lambda _app: False)
        denied = denied_registry.get("app.open").handler(name="powershell", elevated=True)
        self.assertFalse(denied.ok)
        self.assertEqual(denied.error_code, "elevation_denied_or_unavailable")

    def test_catalog_registers_browser_window_close(self):
        registry = ToolRegistry()
        register_builtin(registry, browser_check=lambda: True, keyboard_sender=lambda _keys: True)
        self.assertIsNotNone(default_catalog().get("browser.close_window"))
        self.assertIsNotNone(registry.get("browser.close_window"))


class BrowserCloseTests(unittest.TestCase):
    def test_close_all_tabs_routes_to_active_browser_window_close(self):
        phrases = ("закрой все вкладки", "закрой все вкладки браузера", "close all tabs",
                   "close the browser window")
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                self.assertEqual(intent.name, "browser.close_window")

    def test_current_tab_and_all_tabs_are_distinct(self):
        self.assertEqual(default_nlu().parse("закрой вкладку")[0].name, "browser.close_tab")
        self.assertEqual(default_nlu().parse("закрой все вкладки")[0].name, "browser.close_window")

    def test_close_all_tabs_verifies_identified_browser(self):
        from tests.test_stage64e_windows import FakeApi, W, manager
        api = FakeApi([W(1, "Browser", "chrome.exe", foreground=True)])
        registry = ToolRegistry()
        register_builtin(registry, browser_check=lambda: True, window_manager=manager(api))
        result = registry.get("browser.close_window").handler()
        self.assertTrue(result.ok)
        self.assertEqual(api.log, [("close", 1)])
        self.assertTrue(result.data.get("closes_all_tabs"))
        # Focus changed after the initial browser check: never close the new app.
        api.wins = [W(2, "Notes", "notepad.exe", foreground=True)]
        self.assertFalse(registry.get("browser.close_window").handler().ok)
        self.assertEqual(api.log, [("close", 1)])


class MinimizeAllFeedbackTests(unittest.TestCase):
    def test_shell_fallback_reports_remaining_windows(self):
        class FakeWindows:
            def EnumWindows(self, callback, param):
                callback(101, param)
                callback(202, param)
                return True

            def IsWindowVisible(self, hwnd):
                return True

            def IsIconic(self, hwnd):
                # Some special windows remain reported as non-iconic even after Win+M.
                return False

            def ShowWindowAsync(self, hwnd, command):
                return True

            def ShowWindow(self, hwnd, command):
                return True

            def PostMessageW(self, *args):
                return True

        with patch.object(builtin, "_send_alt_shortcut", return_value=True), patch.object(builtin.time, "sleep"):
            result = builtin._minimize_all_windows(FakeWindows())
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "partial_minimize")
        self.assertEqual(result.data.get("shortcut"), "Win+M")
        self.assertIn("0 of 2", Responder().failure(result, "en"))

    def test_unverified_shortcut_is_reported_as_a_request(self):
        with patch.object(builtin, "_send_alt_shortcut", return_value=True):
            result = builtin._minimize_all_windows(object())
        response = Responder().success(Intent("window.minimize_all", {}, 1.0, "ru", "сверни все окна"), [result], "ru")
        self.assertTrue(result.ok)
        self.assertIn("не удалось проверить", response)

    def test_minimize_all_has_direct_nlu_route(self):
        for phrase in ("сверни все окна", "убери все окна", "покажи рабочий стол", "minimize all windows"):
            with self.subTest(phrase=phrase):
                self.assertEqual(default_nlu().parse(phrase)[0].name, "window.minimize_all")

    def test_successful_minimize_all_has_successful_voice_response(self):
        response = Responder().success(Intent("window.minimize_all", {}, 1.0, "ru", "сверни все окна"),
                                       [ToolResult.success("minimized_all", windows_minimized=4,
                                                           windows_remaining=0)], "ru")
        self.assertEqual(response, "Свернул все окна.")


def builtin_abs_floor():
    from jarvisai.voice.vad import ABS_FLOOR_DB
    return ABS_FLOOR_DB


class WakeSensitivityTests(unittest.TestCase):
    def test_waiting_state_uses_larger_preroll_and_more_sensitive_vad(self):
        self.assertGreaterEqual(PREROLL_FRAMES, 20)
        self.assertEqual(WAKE_START_FRAMES, 1)
        self.assertGreaterEqual(WAKE_VAD_BONUS, 0.20)

    def test_default_threshold_is_less_strict_but_still_confidence_gated(self):
        from jarvisai.voice.pipeline import PipelineConfig, WAKE_ABS_FLOOR_DB, WAKE_VAD_BONUS
        self.assertEqual(PipelineConfig().wake_threshold, 0.32)
        self.assertLess(wake.min_conf(PipelineConfig().wake_threshold), 0.50)
        self.assertGreater(wake.min_conf(PipelineConfig().wake_threshold), 0.45)
        self.assertLess(WAKE_ABS_FLOOR_DB, builtin_abs_floor())
        self.assertGreaterEqual(WAKE_VAD_BONUS, 0.20)
        self.assertLess(wake.min_conf(0.0), wake.min_conf(1.0))


if __name__ == "__main__":
    unittest.main()
