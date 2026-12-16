"""RC17: native foreground activation without reporting a Z-order change as focus."""
from __future__ import annotations

import ctypes
import unittest
from ctypes import wintypes
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from jarvisai.winctl.api import Win32WindowApi, WindowInfo
from jarvisai.winctl.manager import WindowManager


class FocusFakes:
    def __init__(self):
        self.hwnd = 0x1_AABBCCDD
        self.foreground = 0x1_EEFF1234
        self.attached = []
        self.top_calls = 0
        self.set_fg_calls = 0

    def IsWindow(self, hwnd): return hwnd == self.hwnd
    def IsIconic(self, hwnd): return False
    def GetForegroundWindow(self): return self.foreground
    def GetAncestor(self, hwnd, _): return hwnd
    def GetWindowThreadProcessId(self, hwnd, ptr):
        if ptr is not None:
            ctypes.cast(ptr, ctypes.POINTER(wintypes.DWORD)).contents.value = 4242 if hwnd == self.hwnd else 1111
        return 22 if hwnd == self.hwnd else 11
    def BringWindowToTop(self, hwnd):
        self.top_calls += 1
        return True
    def SetForegroundWindow(self, hwnd):
        self.set_fg_calls += 1
        # Win32 may refuse the direct request and accept it only after a
        # bounded AttachThreadInput. Always verify actual HWND independently.
        if self.attached:
            self.foreground = hwnd
            return True
        return False
    def AttachThreadInput(self, caller, tid, attach):
        self.attached.append((caller, tid)) if attach else self.attached.remove((caller, tid))
        return True
    def SetActiveWindow(self, hwnd): return hwnd


class FocusWin32Tests(unittest.TestCase):
    def make(self):
        u32 = FocusFakes()
        win = object.__new__(Win32WindowApi)
        win.u32 = u32
        win.k32 = SimpleNamespace(GetCurrentThreadId=lambda: 1)
        win.ct = ctypes
        win.wt = wintypes
        return win, u32

    def test_retry_with_attached_input_and_always_detach(self):
        win, native = self.make()
        self.assertTrue(win.focus(native.hwnd))
        self.assertEqual(native.foreground, native.hwnd)
        self.assertEqual(native.attached, [])
        self.assertEqual(native.top_calls, 1)
        self.assertEqual(native.set_fg_calls, 2)

    def test_foreground_denied_never_succeeds_just_because_z_order_changed(self):
        win, native = self.make()
        native.SetForegroundWindow = lambda hwnd: False
        self.assertFalse(win.focus(native.hwnd))
        self.assertEqual(native.foreground, 0x1_EEFF1234)
        self.assertEqual(native.attached, [])

    def test_64bit_handle_functions_are_declared_pointer_sized(self):
        mockuser, mockkernel = MagicMock(), MagicMock()
        with patch('jarvisai.winctl.api.sys.platform', 'win32'), patch.object(
            ctypes, 'WinDLL', side_effect=[mockuser, mockkernel], create=True
        ):
            Win32WindowApi()
        self.assertEqual(ctypes.sizeof(mockuser.BringWindowToTop.argtypes[0]), ctypes.sizeof(ctypes.c_void_p))
        self.assertEqual(ctypes.sizeof(mockuser.WindowFromPoint.restype), ctypes.sizeof(ctypes.c_void_p))
        self.assertEqual(ctypes.sizeof(mockkernel.CloseHandle.argtypes[0]), ctypes.sizeof(ctypes.c_void_p))


class SafeTitlebarTests(unittest.TestCase):
    def make(self, hit=2, window=100):
        native = MagicMock()
        win = object.__new__(Win32WindowApi)
        win.u32, win.ct, win.wt = native, ctypes, wintypes
        native.IsWindow.return_value = True
        native.IsWindowVisible.return_value = True
        native.IsIconic.return_value = False
        native.GetWindowLongW.side_effect = lambda hwnd, index: 0x00C00000 if index == -16 else 0
        native.GetWindowRect.side_effect = lambda hwnd, ptr: self._set_rect(ptr)
        native.GetAsyncKeyState.return_value = 0
        native.WindowFromPoint.return_value = window
        native.GetAncestor.side_effect = lambda hwnd, flag: hwnd
        native.SendMessageTimeoutW.side_effect = lambda *args: self._set_hit(args[-1], hit)
        native.GetCursorPos.side_effect = lambda ptr: self._set_cursor(ptr, 10, 20)
        native.SetCursorPos.return_value = 1
        return win, native

    @staticmethod
    def _set_rect(ptr):
        obj = ctypes.cast(ptr, ctypes.POINTER(wintypes.RECT)).contents
        obj.left, obj.top, obj.right, obj.bottom = 0, 0, 600, 420
        return 1

    @staticmethod
    def _set_hit(ptr, hit):
        ctypes.cast(ptr, ctypes.POINTER(ctypes.c_size_t)).contents.value = hit
        return 1

    @staticmethod
    def _set_cursor(ptr, x, y):
        obj = ctypes.cast(ptr, ctypes.POINTER(wintypes.POINT)).contents
        obj.x, obj.y = x, y
        return 1

    def test_only_verified_native_caption_may_receive_click(self):
        win, native = self.make()
        self.assertTrue(win.activate_caption(100))
        self.assertEqual(native.mouse_event.call_count, 2)

    def test_client_content_is_never_clicked(self):
        win, native = self.make(hit=1)
        self.assertFalse(win.activate_caption(100))
        native.mouse_event.assert_not_called()

    def test_foreign_overlay_is_never_clicked(self):
        win, native = self.make(window=200)
        self.assertFalse(win.activate_caption(100))
        native.mouse_event.assert_not_called()

    def test_user_held_modifier_is_never_interrupted(self):
        win, native = self.make()
        native.GetAsyncKeyState.return_value = -32768
        self.assertFalse(win.activate_caption(100))
        native.mouse_event.assert_not_called()


class CaptionFallbackManagerTests(unittest.TestCase):
    def make(self, name='cloudflare'):
        class API:
            focused = False
            clicks = 0
            def enum_windows(self):
                return [self.get_info(100)]
            def get_info(self, hwnd):
                return WindowInfo(100, 'Cloudflare One Client', 4242,
                                  process='cloudflare warp.exe', foreground=self.focused)
            def focus(self, hwnd): return False
            def activate_caption(self, hwnd):
                self.clicks += 1
                self.focused = True
                return True
        api = API()
        return WindowManager(api, sleep=lambda _: None), api

    def test_caption_fallback_can_prove_foreground(self):
        manager, api = self.make()
        result = manager.act('focus', 'cloudflare')
        self.assertTrue(result.ok, result)
        self.assertEqual(api.clicks, 1)

    def test_caption_is_not_clicked_if_application_is_not_known(self):
        manager, api = self.make()
        result = manager.act('focus', 'unfamiliar unknown')
        self.assertFalse(result.ok)
        self.assertEqual(api.clicks, 0)

    def test_caption_attempt_without_foreground_still_fails(self):
        manager, api = self.make()
        api.activate_caption = lambda _: True
        result = manager.act('focus', 'cloudflare')
        self.assertFalse(result.ok)
        self.assertEqual(result.code, 'focus_denied')

    def test_native_owned_popup_with_separate_pid_is_verified(self):
        manager, api = self.make()
        api.get_foreground_info = lambda: WindowInfo(
            202, 'Cloudflare One Client', 5001, process='some-ui-host.exe', foreground=True)
        api.foreground_is_owned_surface = lambda chosen, active: (chosen, active) == (100, 202)
        result = manager.act('focus', 'cloudflare')
        self.assertTrue(result.ok, result)
        self.assertEqual(api.clicks, 0)

    def test_foreign_unowned_popup_remains_unconfirmed(self):
        manager, api = self.make()
        api.get_foreground_info = lambda: WindowInfo(
            202, 'Cloudflare One Client', 5001, process='some-ui-host.exe', foreground=True)
        api.foreground_is_owned_surface = lambda chosen, active: False
        api.activate_caption = lambda _: False
        result = manager.act('focus', 'cloudflare')
        self.assertFalse(result.ok, result)


if __name__ == '__main__':
    unittest.main()
