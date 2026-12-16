"""RC12: identical app resolution for launching, window predicates and focus."""
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
import psutil  # import before monkeypatching sys.platform for fake Windows UIA

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from jarvisai.ui_automation.windows import WindowsUIAutomation
from jarvisai.winctl.manager import WindowManager


class FakeControl:
    def __init__(self, name, kind='Window', children=(), pid=999999, hwnd=11):
        self.Name = name
        self.ControlTypeName = kind + 'Control'
        self.ProcessId = pid
        self.NativeWindowHandle = hwnd
        self.IsOffscreen = False
        self._children = list(children)

    def GetChildren(self):
        return self._children


class FakeApi:
    def __init__(self, windows):
        self.root = FakeControl('Desktop', 'Pane', windows)
        self.foreground = windows[0]

    @contextmanager
    def UIAutomationInitializerInThread(self):
        yield

    def GetRootControl(self):
        return self.root

    def GetForegroundControl(self):
        return self.foreground


class SpokenWindowNames(unittest.TestCase):
    def test_window_manager_uses_same_russian_alias_as_workflow(self):
        for title, canonical in [('клаудфлэр', 'cloudflare'), ('Хапп', 'happ'),
                                 ('майнкрафт лаунчер', 'minecraft_launcher')]:
            with self.subTest(title=title):
                target = WindowManager(None).build_target(title)
                expected = WindowManager(None).build_target(canonical)
                self.assertEqual(target.process_names, expected.process_names)
                self.assertEqual(target.title_names, expected.title_names)

    @patch('jarvisai.ui_automation.windows.sys.platform', 'win32')
    def test_cloudflare_spoken_name_finds_real_english_window_for_text(self):
        cloud = FakeControl('Cloudflare One Client', children=[FakeControl('Отключено', 'Text')])
        backend = WindowsUIAutomation(FakeApi([cloud]), visual_text_reader=lambda hwnd, text: None)
        result = backend.element_state('Отключено', 'клаудфлэр', 'text')
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data['state'], 'true')
        self.assertEqual(result.data['source'], 'uia')

    @patch('jarvisai.ui_automation.windows.sys.platform', 'win32')
    def test_happ_spoken_name_finds_versioned_window(self):
        from unittest.mock import Mock
        happ = FakeControl('Happ 2.9.1 (537)', pid=999999)
        backend = WindowsUIAutomation(FakeApi([happ]))
        # An explicit mocked process provides process identity for a versioned title.
        with patch('psutil.Process', return_value=Mock(**{'name.return_value': 'Happ.exe'})):
            result = backend.inspect(window='хапп')
        self.assertTrue(result.ok, result.message)

    @patch('jarvisai.ui_automation.windows.sys.platform', 'win32')
    def test_unknown_title_does_not_match_browser_cloudflare_documentation(self):
        cloud_doc = FakeControl('Cloudflare documentation - Yandex Browser', pid=999999)
        backend = WindowsUIAutomation(FakeApi([cloud_doc]))
        from unittest.mock import Mock
        with patch('psutil.Process', return_value=Mock(**{'name.return_value': 'browser.exe'})):
            result = backend.element_state('Отключено', 'клаудфлэр', 'text')
        self.assertFalse(result.ok)
        self.assertIn('окно не найдено', result.message)

    @patch('jarvisai.ui_automation.windows.sys.platform', 'win32')
    def test_multiple_exact_app_windows_are_ambiguous(self):
        api = FakeApi([FakeControl('Cloudflare One Client', hwnd=1),
                       FakeControl('Cloudflare One Client', hwnd=2)])
        result = WindowsUIAutomation(api).element_state('Отключено', 'клаудфлэр', 'text')
        self.assertFalse(result.ok)
        self.assertIn('несколько окон', result.message)


    @patch('jarvisai.ui_automation.windows.sys.platform', 'win32')
    def test_exact_browser_title_cannot_impersonate_known_app(self):
        from unittest.mock import Mock
        browser_tab = FakeControl('Cloudflare One Client')
        backend = WindowsUIAutomation(FakeApi([browser_tab]))
        with patch('psutil.Process', return_value=Mock(**{'name.return_value': 'browser.exe'})):
            result = backend.element_state('Отключено', 'клаудфлэр', 'text')
        self.assertFalse(result.ok)
        self.assertIn('окно не найдено', result.message)

    @patch('jarvisai.ui_automation.windows.sys.platform', 'win32')
    def test_named_window_ocr_focused_and_retried_once(self):
        from unittest.mock import Mock
        from jarvisai.vision.visible_text import TextObservation
        from jarvisai.vision.tristate import Tri
        from jarvisai.winctl.manager import WindowOpResult
        cloud = FakeControl('Cloudflare One Client')
        api = FakeApi([cloud])
        backend = WindowsUIAutomation(api)
        observations = [TextObservation(Tri.UNKNOWN, 'ocr', 'window_not_foreground'),
                        TextObservation(Tri.TRUE, 'ocr', 'recognized')]
        manager = Mock()
        manager.act.return_value = WindowOpResult(True, 'focus', 'ok')
        with patch('jarvisai.vision.visible_text.observe_visible_text', side_effect=observations) as reader, \
             patch('jarvisai.winctl.manager.default_window_manager', return_value=manager):
            result = backend.element_state('Отключено', 'клаудфлэр', 'text')
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data['state'], 'true')
        self.assertEqual(reader.call_count, 2)
        manager.act.assert_called_once_with('focus', 'cloudflare')

    @patch('jarvisai.ui_automation.windows.sys.platform', 'win32')
    def test_focus_denied_leaves_ocr_state_unknown(self):
        from unittest.mock import Mock
        from jarvisai.vision.visible_text import TextObservation
        from jarvisai.vision.tristate import Tri
        from jarvisai.winctl.manager import WindowOpResult
        cloud = FakeControl('Cloudflare One Client')
        backend = WindowsUIAutomation(FakeApi([cloud]))
        manager = Mock()
        manager.act.return_value = WindowOpResult(False, 'focus', 'focus_denied')
        with patch('jarvisai.vision.visible_text.observe_visible_text',
                   return_value=TextObservation(Tri.UNKNOWN, 'ocr', 'window_not_foreground')) as reader, \
             patch('jarvisai.winctl.manager.default_window_manager', return_value=manager):
            result = backend.element_state('Отключено', 'клаудфлэр', 'text')
        self.assertFalse(result.ok)
        self.assertEqual(result.data['state'], 'unknown')
        reader.assert_called_once()


if __name__ == '__main__':
    unittest.main()
