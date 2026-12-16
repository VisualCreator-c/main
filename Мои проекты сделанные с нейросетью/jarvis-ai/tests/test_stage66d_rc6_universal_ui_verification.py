"""RC6: generic click-state verification and process/window detection regressions."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
import unittest

import numpy as np

from jarvisai.tools.registry import ToolRegistry
from jarvisai.ui_automation import visual_buttons as vb
from jarvisai.workflows.tools import register_workflow_tools, _process_identifies_app
from jarvisai.winctl.api import WindowInfo
from jarvisai.winctl.manager import WindowManager
from tests.test_stage66e_ocr_setup_and_buttons import (
    ClickBoundTests, FakeScreen, window_image,
)


class LocalVerificationTests(ClickBoundTests):
    """Uses the already-tested mocked Windows UIA and screen surface."""

    def test_tiny_icon_change_confirms_click_even_when_full_window_does_not(self):
        before = window_image()
        after = before.copy()
        after[70:90, 290:310] += 45
        self.assertFalse(vb.window_changed(before, after))
        self.assertTrue(vb.button_region_changed(before, after, (300, 80), (40, 40)))
        screen = FakeScreen([before, after])
        result = self.backend(screen).click_bound("Отключить")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data["verification"], "button_region_changed")
        self.assertEqual(len(screen.clicks), 1)

    def test_unrelated_small_animation_is_not_proof_of_a_click(self):
        before = window_image()
        after = before.copy()
        after[0:12, 0:20] = 250
        self.assertFalse(vb.button_region_changed(before, after, (300, 80), (40, 40)))
        screen = FakeScreen([before, after])
        with patch("jarvisai.ui_automation.windows.time.sleep"), patch(
            "jarvisai.ui_automation.windows.time.monotonic", side_effect=[0, 0.1, 5.0]
        ):
            result = self.backend(screen).click_bound("Отключить")
        self.assertFalse(result.ok)
        self.assertTrue(result.data.get("clicked"))
        self.assertEqual(result.error_code, "ui_unconfirmed")

    def test_no_visual_change_even_after_click_is_unconfirmed(self):
        before = window_image()
        self.assertFalse(vb.button_region_changed(before, before, (300, 80), (40, 40)))
        self.assertFalse(vb.structural_window_change(before, before))


class AppIdentityTests(unittest.TestCase):
    @staticmethod
    def manager(windows=()):
        actual = WindowManager(None)
        return SimpleNamespace(build_target=actual.build_target,
                               list_windows=lambda name: list(windows))

    def check(self, manager, processes, name="cloudflare"):
        registry = ToolRegistry()
        register_workflow_tools(registry, lambda: ".", window_manager=manager)
        fake_processes = [SimpleNamespace(info={"name": name}) for name in processes]
        with patch("psutil.process_iter", return_value=iter(fake_processes)):
            return registry.get("workflow.check_app").handler(name)

    def test_unregistered_vendor_process_is_found_by_runtime_alias(self):
        manager = self.manager()
        target = manager.build_target("cloudflare")
        self.assertIn("cloudflare warp.exe", target.process_names)
        self.assertIn("cloudflare one client.exe", target.process_names)
        self.assertTrue(_process_identifies_app("Cloudflare WARP.exe", "cloudflare", target))
        result = self.check(manager, ["Cloudflare WARP.exe"])
        self.assertTrue(result.ok)
        self.assertTrue(result.data["exists"])
        self.assertEqual(result.data["source"], "process")

    def test_disconnected_gui_still_counts_as_running_process(self):
        result = self.check(self.manager(), ["CloudflareWARP.exe"])
        self.assertTrue(result.ok)
        self.assertTrue(result.data["exists"])

    def test_absent_process_enters_else_branch(self):
        result = self.check(self.manager(), ["notepad.exe"])
        self.assertTrue(result.ok)
        self.assertFalse(result.data["exists"])

    def test_window_fallback_finds_named_non_browser_app(self):
        wnd = WindowInfo(hwnd=3, title="Cloudflare One Client", pid=33, process="someclient.exe")
        result = self.check(self.manager([wnd]), ["notepad.exe"])
        self.assertTrue(result.ok)
        self.assertTrue(result.data["exists"])
        self.assertEqual(result.data["source"], "window")

    def test_browser_tab_title_does_not_make_app_running(self):
        browser = WindowInfo(hwnd=4, title="Cloudflare One Client", pid=44, process="chrome.exe")
        result = self.check(self.manager([browser]), ["chrome.exe"])
        self.assertTrue(result.ok)
        self.assertFalse(result.data["exists"])

    def test_unrelated_process_with_similar_name_is_not_identity(self):
        target = self.manager().build_target("cloudflare")
        self.assertFalse(_process_identifies_app("Notes Cloudflare Guide.exe", "cloudflare", target))
        self.assertFalse(_process_identifies_app("Cloudflares.exe", "cloudflare", target))


if __name__ == "__main__":
    unittest.main()
