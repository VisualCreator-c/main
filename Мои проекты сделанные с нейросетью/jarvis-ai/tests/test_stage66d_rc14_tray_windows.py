"""RC14: regression tests for titled tray windows and related HWND activation."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from types import SimpleNamespace
import unittest

from jarvisai.winctl.api import Win32WindowApi, WindowInfo
from jarvisai.winctl.manager import WindowManager


class FakeUser32:
    def __init__(self):
        self.visible = True
        self.owner = 0
        self.exstyle = 0
        self.title = "Cloudflare One Client"
        self.width = 640
        self.height = 620
        self.roots = {100: 100, 101: 100, 201: 201}
        self.pids = {100: 42, 101: 42, 201: 7}

    def IsWindowVisible(self, hwnd): return self.visible
    def GetWindow(self, hwnd, cmd): return self.owner
    def GetWindowLongW(self, hwnd, index): return self.exstyle
    def GetWindowRect(self, hwnd, ptr):
        rect = ctypes.cast(ptr, ctypes.POINTER(wintypes.RECT)).contents
        rect.left, rect.top, rect.right, rect.bottom = 0, 0, self.width, self.height
        return 1
    def GetAncestor(self, hwnd, selector): return self.roots.get(hwnd, hwnd)
    def GetWindowThreadProcessId(self, hwnd, ptr):
        ctypes.cast(ptr, ctypes.POINTER(wintypes.DWORD)).contents.value = self.pids.get(hwnd, 0)
        return 2


class TrayWindowTests(unittest.TestCase):
    def setUp(self):
        self.api = object.__new__(Win32WindowApi)
        self.api.ct = ctypes
        self.api.wt = wintypes
        self.api.u32 = FakeUser32()
        self.api._cloaked = lambda hwnd: False
        self.api._title = lambda hwnd: self.api.u32.title

    def test_large_owned_tray_window_is_discoverable(self):
        self.api.u32.owner = 7
        self.assertTrue(self.api._is_app_window(100))

    def test_tool_window_is_discoverable_if_activatable(self):
        self.api.u32.exstyle = 0x80
        self.assertTrue(self.api._is_app_window(100))

    def test_tooltip_or_notification_is_not_treated_as_app_window(self):
        self.api.u32.owner = 7
        self.api.u32.width = 160
        self.assertFalse(self.api._is_app_window(100))

    def test_auxiliary_window_without_title_is_not_allowed(self):
        self.api.u32.exstyle = 0x80
        self.api.u32.title = ""
        self.assertFalse(self.api._is_app_window(100))

    def test_noactivate_window_is_not_considered_focusable(self):
        self.api.u32.exstyle = 0x80 | 0x08000000
        self.assertFalse(self.api._is_app_window(100))

    def test_owned_popup_of_same_process_is_foreground(self):
        self.assertTrue(self.api._same_foreground_surface(100, 101))

    def test_different_owner_or_process_not_foreground(self):
        self.assertFalse(self.api._same_foreground_surface(100, 201))
        self.api.u32.roots[201] = 100
        self.assertFalse(self.api._same_foreground_surface(100, 201))

    def test_window_not_foreground_just_because_visible(self):
        self.api.u32.roots[101] = 101
        self.assertFalse(self.api._same_foreground_surface(100, 101))


class AsyncFocusTests(unittest.TestCase):
    def test_slow_activation_beyond_600ms_is_observed(self):
        class SlowApi:
            count = 0
            def enum_windows(self):
                return [WindowInfo(100, "Cloudflare One Client", 9, process="cloudflare warp.exe")]
            def get_info(self, hwnd):
                self.count += 1
                return WindowInfo(100, "Cloudflare One Client", 9,
                                  process="cloudflare warp.exe", foreground=self.count > 12)
            def focus(self, hwnd): return False
        api = SlowApi()
        outcome = WindowManager(api, sleep=lambda _: None).act("focus", "клаудфлэр")
        self.assertTrue(outcome.ok, outcome)
        self.assertGreater(api.count, 12)

    def test_unrelated_window_never_confirms_focus_even_after_wait(self):
        class UnfocusedApi:
            def enum_windows(self):
                return [WindowInfo(100, "Cloudflare One Client", 9, process="cloudflare warp.exe")]
            def get_info(self, hwnd):
                return WindowInfo(100, "Cloudflare One Client", 9, process="cloudflare warp.exe", foreground=False)
            def focus(self, hwnd): return False
        outcome = WindowManager(UnfocusedApi(), sleep=lambda _: None).act("focus", "клаудфлэр")
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.code, "focus_denied")


if __name__ == "__main__":
    unittest.main()

class PreferenceAndCanonicalNameTests(unittest.TestCase):
    def test_spoken_and_remembered_display_name_resolve_to_same_application(self):
        from jarvisai.agent.nlu.slots import resolve_app
        from jarvisai.winctl.manager import WindowManager
        self.assertEqual(resolve_app('клаудфлэр'), 'cloudflare')
        self.assertEqual(resolve_app('Cloudflare One Client'), 'cloudflare')
        self.assertEqual(resolve_app('Cloudflare WARP'), 'cloudflare')
        self.assertEqual(WindowManager(None).build_target('Cloudflare One Client').process_names,
                         WindowManager(None).build_target('клаудфлэр').process_names)

    def test_unrelated_title_does_not_normalize_to_cloudflare(self):
        from jarvisai.agent.nlu.slots import resolve_app
        self.assertNotEqual(resolve_app('Cloudflare One Client documentation'), 'cloudflare')
