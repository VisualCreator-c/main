"""Tab reuse and accessible result verification; never interacts with a real browser."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.ui_automation.integrations import play_youtube
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore
from tests.test_happ_and_media import _Control, _UI


class BrowserNavigationTests(unittest.TestCase):
    def _registry(self, process='browser.exe', *, focus_ok=True):
        self.opened = []
        self.typed = []
        self.keys = []
        self.focused = []
        active = SimpleNamespace(process=process, foreground=True, hwnd=8, pid=9)
        manager = SimpleNamespace(list_windows=lambda: [active],
                                  act=lambda action, browser: self.focused.append((action, browser)) or
                                  SimpleNamespace(ok=focus_ok, action=action, code='ok' if focus_ok else 'not_found', title='', detail='', candidates=(), candidate_targets=()))
        registry = ToolRegistry()
        register_builtin(registry, window_manager=manager, browser_check=lambda: True,
                         browser_url_launcher=lambda browser, url: self.opened.append((browser, url)) or
                         ToolResult.success('launch_requested'),
                         keyboard_sender=lambda keys: self.keys.append(keys) or True,
                         text_sender=lambda value: self.typed.append(value) or True)
        return registry

    def test_reuses_selected_browser_tab_instead_of_second_launch(self):
        registry = self._registry()
        with TemporaryDirectory() as tmp:
            core = JarvisCore(registry, lambda _: True)
            store = WorkflowStore(Path(tmp) / 'wf.sqlite')
            try:
                wf = WorkflowService(store, lambda: Tier.MAX, core)
                commands = ['открой YouTube в Яндексе', 'найди там песня 67']
                steps = [item.step.tool for item in wf.program(commands, 'scenario')]
                self.assertEqual(steps, ['browser.open_url', 'browser.navigate_url'])
                key = wf.save('', 'Two stage search', commands, kind='scenario')
                result = wf.run(key)
                self.assertTrue(result.ok, result.message)
            finally:
                store.close()
        self.assertEqual(self.opened, [('yandex_browser', 'https://www.youtube.com')])
        self.assertEqual(self.typed, ['https://www.youtube.com/results?search_query=67'])
        self.assertTrue(any('enter' in key for key in self.keys))
        self.assertFalse(self.focused)

    def test_does_not_send_keys_to_another_browser(self):
        registry = self._registry('firefox.exe', focus_ok=False)
        result = registry.get('browser.navigate_url').handler('https://www.youtube.com/results?search_query=67',
                                                               'yandex_browser')
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, 'not_found')
        self.assertFalse(self.keys)
        self.assertFalse(self.typed)

    def test_invalid_url_fails_without_typing(self):
        registry = self._registry()
        result = registry.get('browser.navigate_url').handler('file:///secret', 'yandex_browser')
        self.assertEqual(result.error_code, 'invalid_args')
        self.assertFalse(self.keys)
        self.assertFalse(self.typed)

    def test_nlu_direct_compound_opens_once_but_followup_search_reuses(self):
        from jarvisai.agent.nlu import default_nlu
        from jarvisai.agent.planner import Planner
        registry = self._registry()
        core = JarvisCore(registry, lambda _: True)
        self.assertTrue(core.handle('открой YouTube в Яндексе и найди там песня 67').ok)
        self.assertEqual(self.opened, [('yandex_browser', 'https://www.youtube.com/results?search_query=67')])
        self.opened.clear()
        core.clear_history()
        self.assertTrue(core.handle('открой YouTube в Яндексе').ok)
        self.assertTrue(core.handle('найди там песня 67').ok)
        self.assertEqual(self.opened, [('yandex_browser', 'https://www.youtube.com')])
        self.assertEqual(self.typed[-1], 'https://www.youtube.com/results?search_query=67')


class AccessibleYoutubeResultsTests(unittest.TestCase):
    def setUp(self):
        wait = patch('jarvisai.ui_automation.integrations._wait', side_effect=lambda probe, _: probe())
        wait.start()
        self.addCleanup(wait.stop)

    def _mock_ui(self, current_url: str, *, video_url='https://www.youtube.com/watch?v=abcdefghijk'):
        address = _Control('Edit', 'Address and search bar', value=current_url)
        document = _Control('Document', 'YouTube', value='')
        pressed = []
        def click():
            pressed.append('open')
            address.value = video_url
            document.children = [_Control('Button', 'Pause', action=lambda: pressed.append('pause'))]
        link = _Control('Hyperlink', 'Video title', action=click, value='')
        link.GetValuePattern = lambda: SimpleNamespace(Value=video_url)
        document.children = [link]
        root = _Control('Window', children=[address, document])
        return _UI(root), pressed

    def test_accepts_verified_address_bar_when_document_url_absent(self):
        ui, pressed = self._mock_ui('https://www.youtube.com/results?search_query=67')
        result = play_youtube(ui, '67', lambda: (8, 9), lambda url: ToolResult.failure('unexpected', url))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(pressed, ['open'])
        self.assertEqual(result.data['url'], 'https://www.youtube.com/watch?v=abcdefghijk')

    def test_wrong_search_query_cannot_click_result(self):
        ui, pressed = self._mock_ui('https://www.youtube.com/results?search_query=DIFFERENT')
        result = play_youtube(ui, '67', lambda: (8, 9), lambda url: ToolResult.success('unexpected'))
        self.assertEqual(result.error_code, 'media_result_unavailable')
        self.assertFalse(pressed)

    def test_unrelated_text_field_cannot_spoof_browser_address(self):
        ui, pressed = self._mock_ui('https://www.youtube.com/results?search_query=67')
        ui.root.children[0].Name = 'Search YouTube'
        result = play_youtube(ui, '67', lambda: (8, 9), lambda url: ToolResult.success('unexpected'))
        self.assertEqual(result.error_code, 'media_result_unavailable')
        self.assertFalse(pressed)

    def test_embedded_document_does_not_hide_main_search_page(self):
        ui, pressed = self._mock_ui('https://www.youtube.com/results?search_query=67')
        ui.root.children[1].children.append(_Control('Document', 'embedded player'))
        result = play_youtube(ui, '67', lambda: (8, 9), lambda url: ToolResult.failure('unexpected', url))
        self.assertTrue(result.ok, result.message)
        self.assertEqual(pressed, ['open'])


if __name__ == '__main__':
    unittest.main()
