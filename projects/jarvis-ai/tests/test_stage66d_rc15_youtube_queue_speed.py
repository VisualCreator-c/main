"""RC15: ordering, URL provenance, safe navigation and adaptive verification."""
from __future__ import annotations

import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from jarvisai.core.types import ToolResult
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.ui_automation.integrations import _wait, play_youtube
from tests.test_happ_and_media import _Control, _UI


FIRST = 'https://www.youtube.com/watch?v=abcdefghijk'
SECOND = 'https://www.youtube.com/watch?v=ABCDEFGHIJK'
THIRD = 'https://www.youtube.com/watch?v=ABCDEFGHIJ1'


class OrderedResultsTests(unittest.TestCase):
    def test_play_first_result_returns_actual_unique_search_order(self):
        query = '67'
        search = 'https://www.youtube.com/results?search_query=67'
        page = _Control('Document', value=search)
        first = _Control('Hyperlink', value=FIRST)
        duplicate = _Control('Hyperlink', value=FIRST)
        second = _Control('Hyperlink', value=SECOND)
        third = _Control('Hyperlink', value=THIRD)
        def click_first():
            page.value = FIRST
            page.children = [_Control('Button', 'Pause (k)')]
        first.action = click_first
        page.children = [first, duplicate, second, third]
        ui = _UI(_Control('Window', children=[page]))
        with patch('jarvisai.ui_automation.integrations._wait', side_effect=lambda probe, seconds: probe()):
            result = play_youtube(ui, query, lambda: (8, 9), lambda url: ToolResult.failure('wrong', url))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data['queue_urls'], (FIRST, SECOND, THIRD))
        self.assertEqual(result.data['video_id'], 'abcdefghijk')
        self.assertEqual(result.data['window'], (8, 9))

    def test_fast_poll_probes_first_without_sleep(self):
        with patch('jarvisai.ui_automation.integrations.time.sleep') as sleep:
            self.assertEqual(_wait(lambda: 'ready', 10.0), 'ready')
            sleep.assert_not_called()


class YoutubeAddressVerificationTests(unittest.TestCase):
    def _read(self, label='Address and search bar'):
        from types import ModuleType
        from unittest.mock import patch
        import sys
        root = _Control('Window', children=[
            _Control('Edit', label, value=FIRST),
            _Control('Document', 'YouTube', value=FIRST)])
        api = _UI(root)
        win32gui = ModuleType('win32gui')
        win32gui.GetForegroundWindow = lambda: 8
        win32gui.GetAncestor = lambda hwnd, flag: 8
        win32process = ModuleType('win32process')
        win32process.GetWindowThreadProcessId = lambda hwnd: (1, 9)
        with patch.dict(sys.modules, {'win32gui': win32gui, 'win32process': win32process}):
            result = api.youtube_active_url()
        return result

    def test_trusts_verified_address_bar(self):
        result = self._read()
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data['url'], FIRST)
        self.assertEqual((result.data['hwnd'], result.data['pid']), (8, 9))

    def test_does_not_trust_document_url_without_browser_address(self):
        result = self._read('Search YouTube')
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, 'ui_unconfirmed')


class NextSearchResultTests(unittest.TestCase):
    def setUp(self):
        self.current = FIRST
        self.keys = []
        self.typed = []
        self.win = SimpleNamespace(foreground=True, process='chrome.exe', title='YouTube', hwnd=33, pid=44)
        self.ui = SimpleNamespace(
            play_youtube=lambda **kwargs: ToolResult.success('media_playing', url=FIRST,
                 verified=True, queue_urls=(FIRST, SECOND, THIRD), video_id='abcdefghijk', window=(33, 44)),
            youtube_active_url=self._youtube_url,
        )
        self.manager = SimpleNamespace(list_windows=lambda name=None: [self.win],
                                       act=lambda action, browser: SimpleNamespace(ok=True, code='ok'))
        self.registry = ToolRegistry()
        register_builtin(self.registry, window_manager=self.manager, ui_automation=self.ui,
                         browser_check=lambda: True,
                         text_sender=lambda value: self._send_text(value),
                         keyboard_sender=lambda keys: self._send_keys(keys))

    def _youtube_url(self):
        return ToolResult.success('youtube_url_confirmed', url=self.current, hwnd=33, pid=44)

    def _send_text(self, value):
        self.typed.append(value)
        self.current = value
        return True

    def _send_keys(self, value):
        self.keys.append(value)
        return True

    def _play_first(self):
        return self.registry.get('workflow.play_first_result').handler('67', 'chrome')

    def _next(self, action='next'):
        return self.registry.get('browser.video_control').handler(action)

    def test_next_follows_search_order_not_youtube_recommendations(self):
        self.assertTrue(self._play_first().ok)
        second = self._next()
        self.assertTrue(second.ok, second.message)
        self.assertEqual(self.current, SECOND)
        self.assertFalse(second.data['playback_verified'])
        self.assertTrue(second.data['page_verified'])
        self.assertEqual(second.data['source'], 'search_results')
        self.assertNotIn(['shift','n'], self.keys)
        third = self._next()
        self.assertTrue(third.ok)
        self.assertEqual(self.current, THIRD)
        self.assertEqual(self._next().error_code, 'media_queue_end')
        previous = self._next('previous')
        self.assertTrue(previous.ok)
        self.assertEqual(self.current, SECOND)

    def test_wrong_tab_never_advances_saved_queue(self):
        self._play_first()
        self.current = 'https://www.youtube.com/watch?v=12345678901'
        result = self._next()
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, 'media_queue_unavailable')
        self.assertEqual(self.typed, [])
        self.assertFalse(self.keys)

    def test_search_page_is_not_watch_page(self):
        self._play_first()
        self.current = 'https://www.youtube.com/results?search_query=67'
        self.assertEqual(self._next().error_code, 'media_context_unconfirmed')
        self.assertEqual(self.typed, [])

    def test_unconfirmed_address_never_sends_shortcut(self):
        self._play_first()
        self.ui.youtube_active_url = lambda: ToolResult.failure('ui_unconfirmed', 'no address')
        self.assertEqual(self._next().error_code, 'media_context_unconfirmed')
        self.assertFalse(self.keys)

    def test_playlist_shortcut_requires_verified_next_index(self):
        self.current = FIRST + '&list=PLTEST123&index=3'
        def next_key(keys):
            self.keys.append(keys)
            if keys == ['shift', 'n']:
                self.current = SECOND + '&list=PLTEST123&index=4'
            return True
        self.registry = ToolRegistry()
        register_builtin(self.registry, window_manager=self.manager, ui_automation=self.ui,
                         browser_check=lambda: True,
                         keyboard_sender=next_key)
        result = self._next()
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data['source'], 'playlist')
        self.assertEqual(self.keys, [['shift', 'n']])

    def test_does_not_accept_unrelated_playlist_after_shortcut(self):
        self.current = FIRST + '&list=PLTEST123&index=3'
        def next_key(keys):
            self.keys.append(keys)
            self.current = SECOND + '&list=OTHER&index=4'
            return True
        self.registry = ToolRegistry()
        register_builtin(self.registry, window_manager=self.manager, ui_automation=self.ui,
                         browser_check=lambda: True, keyboard_sender=next_key)
        with patch('jarvisai.tools.builtin.time.monotonic', side_effect=[0,6]):
            result = self._next()
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, 'media_open_unconfirmed')


if __name__ == '__main__':
    unittest.main()
