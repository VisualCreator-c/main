"""RC13: 64-bit HWND and asynchronous focus verification regression tests."""
from __future__ import annotations

import ctypes
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.winctl.api import Win32WindowApi, WindowInfo
from jarvisai.winctl.manager import WindowManager


class NativeWindowHandleTests(unittest.TestCase):
    def test_get_foreground_handle_uses_pointer_sized_restype(self):
        user32, kernel32 = MagicMock(), MagicMock()
        with patch("jarvisai.winctl.api.sys.platform", "win32"), patch.object(
            ctypes, "WinDLL", side_effect=[user32, kernel32], create=True
        ):
            Win32WindowApi()
        self.assertEqual(ctypes.sizeof(user32.GetForegroundWindow.restype), ctypes.sizeof(ctypes.c_void_p))
        self.assertEqual(user32.GetForegroundWindow.argtypes, ())
        self.assertEqual(ctypes.sizeof(user32.GetWindow.restype), ctypes.sizeof(ctypes.c_void_p))


class DelayedFocusApi:
    def __init__(self, *, becomes_foreground: bool):
        self.hwnd = 0x0000_0001_AABB_CCDD  # greater than 32-bit handle space
        self.w = WindowInfo(self.hwnd, "Cloudflare One Client", 137, process="cloudflare warp.exe")
        self.attempts = 0
        self.requested = False
        self.becomes_foreground = becomes_foreground

    def enum_windows(self):
        return [self.w]

    def get_info(self, hwnd):
        if hwnd != self.hwnd:
            return None
        if self.requested:
            self.attempts += 1
        return WindowInfo(self.hwnd, self.w.title, self.w.pid, self.w.process,
                          foreground=self.requested and self.becomes_foreground and self.attempts >= 3)

    def focus(self, hwnd):
        self.requested = True
        return False  # Windows returns before transition finishes


class DelayedActivationTests(unittest.TestCase):
    def test_delayed_transition_is_success_not_false_failure(self):
        api = DelayedFocusApi(becomes_foreground=True)
        manager = WindowManager(api, sleep=lambda _: None)
        result = manager.act("focus", "cloudflare")
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, "ok")
        self.assertGreaterEqual(api.attempts, 3)

    def test_unrelated_foreground_never_counts_as_success(self):
        api = DelayedFocusApi(becomes_foreground=False)
        manager = WindowManager(api, sleep=lambda _: None)
        result = manager.act("focus", "cloudflare")
        self.assertFalse(result.ok)
        self.assertEqual(result.code, "focus_denied")

    def test_does_not_launch_duplicate_when_existing_window_cannot_focus(self):
        manager = SimpleNamespace(act=lambda action, name: SimpleNamespace(ok=False, code="focus_denied"))
        registry = ToolRegistry()
        with patch("jarvisai.tools.builtin._launch_windows_app", side_effect=AssertionError("must not launch")), patch(
            "jarvisai.tools.builtin.sys.platform", "win32"
        ):
            register_builtin(registry, window_manager=manager)
            result = registry.get("app.open").handler(name="cloudflare")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "focus_unconfirmed")
        self.assertTrue(result.data["already_running"])


if __name__ == "__main__":
    unittest.main()
