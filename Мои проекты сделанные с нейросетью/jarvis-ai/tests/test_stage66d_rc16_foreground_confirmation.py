"""RC16 regression: verify an application's actual foreground window, not a guessed HWND."""
from __future__ import annotations

import unittest

from jarvisai.winctl.api import WindowInfo
from jarvisai.winctl.manager import WindowManager


class MultiSurfaceApi:
    def __init__(self, *, foreground, selected_pid=4242):
        self.chosen = WindowInfo(101, 'Cloudflare One Client', selected_pid,
                                 process='cloudflare warp.exe')
        self.front = foreground
        self.focus_calls = 0
        self.get_calls = 0

    def enum_windows(self):
        # A tray popup can be absent from the filtered EnumWindows list.
        return [self.chosen]

    def get_info(self, hwnd):
        assert hwnd == self.chosen.hwnd
        self.get_calls += 1
        return self.chosen

    def get_foreground_info(self):
        return self.front

    def focus(self, hwnd):
        assert hwnd == self.chosen.hwnd
        self.focus_calls += 1
        return False


class FocusConfirmationTests(unittest.TestCase):
    def _manager(self, foreground):
        api = MultiSurfaceApi(foreground=foreground)
        return WindowManager(api, sleep=lambda _: None), api

    def test_matching_popup_of_same_app_is_already_foreground(self):
        manager, api = self._manager(WindowInfo(
            202, 'Cloudflare One Client', 4242, process='cloudflare warp.exe', foreground=True))
        result = manager.act('focus', 'клаудфлэр')
        self.assertTrue(result.ok, result)
        self.assertEqual(result.code, 'already')
        self.assertEqual(api.focus_calls, 0)

    def test_matching_second_process_of_known_app_is_foreground(self):
        manager, api = self._manager(WindowInfo(
            202, 'Cloudflare One Client', 5000, process='cloudflare one client.exe', foreground=True))
        self.assertTrue(manager.act('focus', 'cloudflare').ok)
        self.assertEqual(api.focus_calls, 0)

    def test_browser_tab_titled_cloudflare_is_not_accepted(self):
        manager, api = self._manager(WindowInfo(
            302, 'Cloudflare One Client', 9000, process='browser.exe', foreground=True))
        result = manager.act('focus', 'cloudflare')
        self.assertFalse(result.ok, result)
        self.assertEqual(result.code, 'focus_denied')
        self.assertEqual(api.focus_calls, 1)

    def test_foreign_application_with_same_title_is_not_accepted(self):
        manager, api = self._manager(WindowInfo(
            302, 'Cloudflare One Client', 9000, process='not-cloudflare.exe', foreground=True))
        self.assertFalse(manager.act('focus', 'cloudflare').ok)

    def test_embedded_ui_child_process_with_matching_title_is_confirmed(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        manager, api = self._manager(WindowInfo(
            202, 'Cloudflare One Client', 5000, process='msedgewebview2.exe', foreground=True))
        def process(pid):
            parents = [SimpleNamespace(pid=4242)] if pid == 5000 else []
            return SimpleNamespace(parents=lambda: parents)
        with patch('psutil.Process', side_effect=process):
            self.assertTrue(manager.act('focus', 'cloudflare').ok)
        self.assertEqual(api.focus_calls, 0)

    def test_embedded_process_without_ancestry_is_rejected(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        manager, api = self._manager(WindowInfo(
            202, 'Cloudflare One Client', 5000, process='msedgewebview2.exe', foreground=True))
        with patch('psutil.Process', return_value=SimpleNamespace(parents=lambda: [])):
            self.assertFalse(manager.act('focus', 'cloudflare').ok)

    def test_browser_tab_is_rejected_even_if_parent_matches(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        manager, api = self._manager(WindowInfo(
            202, 'Cloudflare One Client', 5000, process='browser.exe', foreground=True))
        with patch('psutil.Process', return_value=SimpleNamespace(
                parents=lambda: [SimpleNamespace(pid=4242)])):
            self.assertFalse(manager.act('focus', 'cloudflare').ok)

    def test_not_accepted_just_because_the_popup_is_visible(self):
        manager, api = self._manager(WindowInfo(
            202, 'Cloudflare One Client', 4242, process='cloudflare warp.exe', foreground=False))
        self.assertFalse(manager.act('focus', 'cloudflare').ok)

    def test_unknown_app_requires_same_pid_for_alternate_window(self):
        manager, api = self._manager(WindowInfo(
            202, 'Cloudflare One Client', 9000, process='something.exe', foreground=True))
        self.assertFalse(manager.act('focus', 'custom-unrelated-app').ok)

    def test_window_ref_does_not_accept_alternate_foreground_window(self):
        manager, api = self._manager(WindowInfo(
            202, 'Cloudflare One Client', 4242, process='cloudflare warp.exe', foreground=True))
        from time import monotonic
        manager._selections['window-ref:good'] = (api.chosen, monotonic())
        result = manager.act('focus', 'window-ref:good')
        self.assertFalse(result.ok)
        self.assertEqual(result.code, 'focus_denied')


if __name__ == '__main__':
    unittest.main()
