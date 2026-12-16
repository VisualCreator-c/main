"""RC18: app.open retries bounded asynchronous focus and reports actual worker context."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.winctl.api import WindowInfo


class FakeManager:
    def __init__(self, results, foreground=None):
        self.results = list(results)
        self.calls = []
        self.api = SimpleNamespace(get_foreground_info=lambda: foreground)

    def act(self, action, app):
        self.calls.append((action, app))
        return self.results.pop(0) if self.results else SimpleNamespace(ok=False, code="focus_denied")

    def list_windows(self, app):
        return [WindowInfo(101, "Cloudflare One Client", 4242, process="cloudflare warp.exe")]


def outcome(ok, code):
    return SimpleNamespace(ok=ok, code=code)


class WorkflowFocusTests(unittest.TestCase):
    def call(self, manager, launched=None):
        registry = ToolRegistry()
        with patch('jarvisai.tools.builtin.sys.platform', 'win32'), patch(
                'jarvisai.tools.builtin._launch_windows_app', side_effect=launched if launched is not None else
                AssertionError('Must not start second instance')) as launch, patch(
                'jarvisai.tools.builtin.time.sleep'):
            register_builtin(registry, window_manager=manager)
            result = registry.get('app.open').handler(name='cloudflare')
        return result, launch

    def test_already_running_window_focus_delayed_after_first_denial(self):
        m = FakeManager([outcome(False, 'focus_denied'), outcome(True, 'ok')])
        res, launch = self.call(m)
        self.assertTrue(res.ok, res)
        self.assertTrue(res.data['foreground'])
        self.assertEqual(m.calls, [('focus', 'cloudflare')] * 2)
        launch.assert_not_called()

    def test_never_reports_success_if_denied_even_when_window_is_visibly_top(self):
        fg = WindowInfo(300, 'JarvisAI', 100, process='python.exe', foreground=True)
        m = FakeManager([outcome(False, 'focus_denied')] * 4, foreground=fg)
        res, launch = self.call(m)
        self.assertFalse(res.ok)
        self.assertEqual(res.error_code, 'focus_unconfirmed')
        self.assertIn('JarvisAI', res.message)
        self.assertEqual(res.data['active_process'], 'python.exe')
        self.assertEqual(res.data['target_windows'][0]['title'], 'Cloudflare One Client')
        launch.assert_not_called()

    def test_launch_waits_once_after_focus_denied_when_window_is_initially_missing(self):
        m = FakeManager([outcome(False,'not_found'), outcome(False, 'focus_denied'), outcome(True, 'ok')])
        res, launch = self.call(m, launched=lambda app: True)
        self.assertTrue(res.ok)
        self.assertTrue(res.data['foreground'])
        self.assertEqual(len(m.calls), 3)
        launch.assert_called_once()

    def test_unrelated_active_window_does_not_count_as_focus(self):
        fg = WindowInfo(300, 'Cloudflare One Client', 999, process='browser.exe', foreground=True)
        m = FakeManager([outcome(False, 'focus_denied')] * 4, foreground=fg)
        res, _ = self.call(m)
        self.assertFalse(res.ok)
        self.assertEqual(res.data['active_process'], 'browser.exe')

    def test_access_denied_is_not_retried(self):
        m = FakeManager([outcome(False, 'access_denied')])
        res, _ = self.call(m)
        self.assertFalse(res.ok)
        self.assertEqual(len(m.calls), 1)
        self.assertEqual(res.data['focus_reason'], 'access_denied')

    def test_normal_success_has_no_extra_retry(self):
        m = FakeManager([outcome(True, 'already')])
        res, _ = self.call(m)
        self.assertTrue(res.ok)
        self.assertEqual(len(m.calls), 1)


if __name__ == '__main__':
    unittest.main()
