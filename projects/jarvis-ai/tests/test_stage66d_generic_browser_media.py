"""General browser/media/UI control regression suite (fully hermetic)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import unittest

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import NLU
from jarvisai.agent.nlu.interaction import BROWSERS, browser_id
from jarvisai.core.types import Risk, ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.desktop_media import launch_browser_url, safe_url, send_media_key
from jarvisai.tools.registry import Param, ToolRegistry, ToolSpec
from jarvisai.workflows.contextual import MacroContext
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore
from tempfile import TemporaryDirectory


class NluMediaBrowserTests(unittest.TestCase):
    def setUp(self):
        self.nlu = NLU()

    def intent(self, phrase):
        items = self.nlu.parse(phrase)
        self.assertEqual(len(items), 1, phrase)
        return items[0].name, dict(items[0].slots)

    def test_explicit_installed_browser_semantics(self):
        for phrase, browser, url in (
            ('открой YouTube в Яндексе', 'yandex_browser', 'https://www.youtube.com'),
            ('открой github.com в Firefox', 'firefox', 'https://github.com'),
            ('открой сайт example.org в Opera GX', 'opera_gx', 'https://example.org'),
            ('открой сайт wikipedia.org через Edge', 'edge', 'https://wikipedia.org'),
            ('open twitch.tv in Brave', 'brave', 'https://twitch.tv'),
            ('open youtube in Chrome', 'chrome', 'https://www.youtube.com'),
        ):
            with self.subTest(phrase=phrase):
                name, slots = self.intent(phrase)
                self.assertEqual(name, 'browser.open_url')
                self.assertEqual((slots['browser'], slots['url']), (browser, url))

    def test_media_and_video_short_phrases(self):
        self.assertEqual(self.intent('следующую музыку'), ('media.control', {'action': 'next'}))
        self.assertEqual(self.intent('перелистни следующее видео'),
                         ('browser.video_control', {'action': 'next'}))

    def test_unknown_browser_never_silently_chooses_default(self):
        name, slots = self.intent('открой youtube в выдуманном браузере')
        self.assertEqual(name, 'browser.unknown_browser')
        self.assertIn('выдуманном', slots['browser_name'])

    def test_media_commands_are_separate_from_media_search(self):
        for phrase, expected in (
            ('включи музыку', 'play'), ('останови музыку', 'pause'),
            ('следующая песня', 'next'), ('предыдущий трек', 'previous'),
            ('полностью останови музыку', 'stop'), ('pause music', 'pause'),
            ('next song', 'next'),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(self.intent(phrase), ('media.control', {'action': expected}))
        self.assertEqual(self.intent('включи песню Queen')[0], 'web.play_media')

    def test_video_controls_and_russian_inflections(self):
        for phrase, expected in (
            ('поставь видео на паузу', 'pause'), ('включи следующее видео', 'next'),
            ('перелистай видео', 'next'), ('следующий ролик', 'next'),
            ('прокрути страницу вниз', 'scroll_down'), ('scroll up', 'scroll_up'),
            ('next video', 'next'), ('включи видео', 'play'),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(self.intent(phrase), ('browser.video_control', {'action': expected}))
        self.assertEqual(self.intent('включи следующее видео в Firefox'),
                         ('browser.video_control', {'action': 'next', 'browser': 'firefox'}))

    def test_site_search_then_first_result(self):
        self.assertEqual(self.intent('открой YouTube в Яндексе и найди там песня 67'),
                         ('browser.youtube_search_in', {'browser': 'yandex_browser', 'query': '67'}))
        self.assertEqual(self.intent('запусти первое видео'), ('browser.first_result', {}))
        self.assertEqual(self.intent('открой заметки в вижуал студио код')[0], 'files.open_with')
        self.assertNotIn(self.intent('не включай музыку')[0], {'media.control', 'browser.video_control'})


class ConcreteToolTests(unittest.TestCase):
    def test_url_safety(self):
        for url in ('https://youtube.com/watch?v=abcd', 'http://example.org'):
            self.assertTrue(safe_url(url))
        for url in ('file:///etc/passwd', 'javascript:alert(1)', 'https://foo.com\nevil',
                    'https://user:pass@host.com', 'https://', 'https://evil .org', ''):
            self.assertFalse(safe_url(url), url)

    def test_browser_launch_uses_argv_not_shell_and_only_selected_browser(self):
        calls = []
        result = launch_browser_url('firefox', 'https://example.com/?q=hello%20world',
                                    resolver=lambda browser: Path('C:/Programs/Firefox/firefox.exe'),
                                    spawn=lambda argv, **kw: calls.append((argv, kw)))
        self.assertTrue(result.ok)
        self.assertEqual(calls, [(['C:/Programs/Firefox/firefox.exe', 'https://example.com/?q=hello%20world'],
                                  {'close_fds': True})])
        self.assertFalse(result.data['verified'])

    def test_no_browser_does_not_fall_back(self):
        spawn = Mock()
        self.assertEqual(launch_browser_url('firefox', 'https://example.com',
                                           resolver=lambda _: None, spawn=spawn).error_code, 'not_found')
        self.assertEqual(launch_browser_url('random.exe', 'https://example.com',
                                           resolver=lambda _: Path('random.exe'), spawn=spawn).error_code,
                         'not_supported')
        self.assertEqual(launch_browser_url('chrome', 'file:///etc/passwd',
                                           resolver=lambda _: Path('chrome.exe'), spawn=spawn).error_code,
                         'invalid_args')
        spawn.assert_not_called()

    def test_windows_media_keys_are_sent_without_claiming_playback(self):
        captured = []
        for action, code in [('play', 0xB3), ('pause', 0xB3), ('next', 0xB0),
                             ('previous', 0xB1), ('stop', 0xB2)]:
            result = send_media_key(action, sender=lambda key: captured.append(key) or True)
            self.assertTrue(result.ok)
            self.assertFalse(result.data['verified'])
        self.assertEqual(captured, [0xB3, 0xB3, 0xB0, 0xB1, 0xB2])
        self.assertEqual(send_media_key('garbage', sender=lambda _: True).error_code, 'invalid_args')
        self.assertEqual(send_media_key('next', sender=lambda _: False).error_code, 'tool_error')

    def _registry(self, *, browser=True, manager=None, ui=None):
        registry = ToolRegistry()
        self.keys = []
        self.sent = []
        self.urls = []
        win = SimpleNamespace(foreground=True, process='chrome.exe', title='Some Site - YouTube', hwnd=33, pid=44)
        manager = manager or SimpleNamespace(list_windows=lambda name=None: [win])
        register_builtin(registry, browser_check=lambda: browser, window_manager=manager,
                         ui_automation=ui, keyboard_sender=lambda keys: self.keys.append(keys) or True,
                         media_sender=lambda vk: self.sent.append(vk) or True,
                         browser_url_launcher=lambda br, url: self.urls.append((br, url)) or
                             ToolResult.success('requested', verified=False))
        return registry

    def test_registry_wiring_and_media(self):
        reg = self._registry()
        self.assertTrue(reg.get('browser.open_url').handler('https://example.com', 'chrome').ok)
        self.assertEqual(self.urls, [('chrome', 'https://example.com')])
        self.assertTrue(reg.get('media.control').handler('next').ok)
        self.assertEqual(self.sent, [0xB0])

    def test_video_requires_browser_foreground(self):
        reg = self._registry(browser=False)
        result = reg.get('browser.video_control').handler('next')
        self.assertEqual(result.error_code, 'not_found')
        self.assertFalse(self.keys)

    def test_video_uses_accessible_controls_before_shortcuts(self):
        ui = SimpleNamespace(invoke=Mock(return_value=ToolResult.success('invoked')))
        reg = self._registry(ui=ui)
        result = reg.get('browser.video_control').handler('pause')
        self.assertTrue(result.ok)
        self.assertEqual(result.data['element'], 'Pause')
        ui.invoke.assert_called_once_with(element='Pause', control_type='button')
        self.assertFalse(self.keys)

    def test_video_does_not_send_site_shortcuts_on_unknown_site(self):
        ui = SimpleNamespace(invoke=lambda **_: ToolResult.failure('not_found', 'no control'))
        win = SimpleNamespace(foreground=True, process='chrome.exe', title='Bank Account', hwnd=33, pid=44)
        reg = self._registry(ui=ui, manager=SimpleNamespace(list_windows=lambda name=None: [win]))
        result = reg.get('browser.video_control').handler('next')
        self.assertEqual(result.error_code, 'media_context_unconfirmed')
        self.assertFalse(self.keys)

    def test_video_shortcuts_are_youtube_only_and_unverified(self):
        ui = SimpleNamespace(invoke=lambda **_: ToolResult.failure('not_found', 'no control'))
        reg = self._registry(ui=ui)
        result = reg.get('browser.video_control').handler('next')
        # A YouTube *title* is not a verified playback queue. Shift+N can
        # launch an unrelated recommendation; reject it without a URL.
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, 'media_context_unconfirmed')
        self.assertFalse(self.keys)
        result = reg.get('browser.video_control').handler('scroll_down')
        self.assertTrue(result.ok)
        self.assertEqual(self.keys[-1], ['pagedown'])

    def test_selected_browser_mismatch_never_invokes_ui_automation(self):
        ui = SimpleNamespace(invoke=Mock(return_value=ToolResult.success('invoked')))
        manager = SimpleNamespace(
            list_windows=lambda name=None: [SimpleNamespace(foreground=True, process='firefox.exe', title='YouTube')],
            act=lambda action, name: SimpleNamespace(ok=True, action=action, code='ok', title='YouTube'))
        reg = self._registry(ui=ui, manager=manager)
        result = reg.get('browser.video_control').handler('pause', 'chrome')
        self.assertEqual(result.error_code, 'focus_denied')
        ui.invoke.assert_not_called()
        self.assertFalse(self.keys)

    def test_selected_browser_fail_closed_on_ambiguous_focus(self):
        ui = SimpleNamespace(invoke=Mock())
        manager = SimpleNamespace(list_windows=lambda name=None: [],
                                  act=lambda action, name: SimpleNamespace(
                                      ok=False, action=action, code='ambiguous', title='', candidates=('A', 'B'),
                                      candidate_targets=(), detail='multiple'))
        reg = self._registry(ui=ui, manager=manager)
        result = reg.get('browser.video_control').handler('next', 'chrome')
        self.assertEqual(result.error_code, 'ambiguous')
        ui.invoke.assert_not_called()


class ContextTests(unittest.TestCase):
    def test_free_catalog_allows_media_keys_and_opening_urls(self):
        from jarvisai.tools.catalog import default_catalog
        for name in ('media.control', 'browser.open_url'):
            spec = default_catalog().get(name)
            self.assertIsNotNone(spec)
            self.assertEqual(spec.min_plan, Tier.FREE)
        self.assertEqual(default_catalog().get('workflow.play_first_result').min_plan, Tier.PRO)
        self.assertEqual(default_catalog().get('browser.video_control').min_plan, Tier.PRO)

    def test_contextual_search_cleans_deictics(self):
        from jarvisai.agent.dialogue import DialogueState
        from jarvisai.core.types import Intent
        state = DialogueState(last_site='youtube', last_browser='firefox')
        for phrase in ('там песню 67', 'там песня 67', 'песню 67', 'там видео 67'):
            result = state.resolve(Intent('web.search', {'query': phrase}, 1.0, 'ru', phrase))
            self.assertEqual(result.name, 'browser.youtube_search_in')
            self.assertEqual(result.slots, {'browser': 'firefox', 'query': '67', 'reuse_tab': True})

    def test_unknown_browser_is_refused_without_fallback(self):
        actions = []
        reg = ToolRegistry()
        register_builtin(reg, browser_url_launcher=lambda br, url: actions.append((br, url)) or
                         ToolResult.success('opened'))
        core = JarvisCore(reg, lambda _: True)
        result = core.handle('открой YouTube в выдуманном браузере')
        self.assertFalse(result.ok)
        self.assertIn('браузер', result.text.casefold())
        self.assertFalse(actions)

    def test_generic_browser_macro_context_tracks_search(self):
        context = MacroContext()
        context.observe([SimpleNamespace(tool='browser.open_url', args={'url': 'https://www.youtube.com',
                                                                       'browser': 'firefox'})])
        search = context.contextual_steps('найди там песню 67')
        self.assertEqual(search[0].tool, 'browser.navigate_url')
        self.assertEqual(search[0].args['browser'], 'firefox')
        played = context.contextual_steps('запусти первое видео')
        self.assertEqual(played[0].tool, 'workflow.play_first_result')
        self.assertEqual(played[0].args, {'browser': 'firefox', 'query': '67'})

    def test_direct_commands_share_you_tube_search_context(self):
        calls = []
        reg = ToolRegistry()
        register_builtin(reg, browser_url_launcher=lambda br, url: calls.append(('open', br, url)) or
                         ToolResult.success('requested', verified=False))
        reg._tools['workflow.play_first_result'] = ToolSpec(
            'workflow.play_first_result', 'test',
            (Param('query', str), Param('browser', str, False, 'yandex_browser')), Risk.SAFE,
            lambda query, browser='yandex_browser': calls.append(('play', browser, query)) or
            ToolResult.success('media_playing', verified=True))
        core = JarvisCore(reg, lambda _: True)
        first = core.handle('открой YouTube в Яндексе и найди там песня 67')
        self.assertTrue(first.ok, first.text)
        second = core.handle('запусти первое видео')
        self.assertTrue(second.ok, second.text)
        self.assertEqual(calls[0], ('open', 'yandex_browser', 'https://www.youtube.com/results?search_query=67'))
        self.assertEqual(calls[1], ('play', 'yandex_browser', '67'))

    def test_without_search_does_not_guess_first_video(self):
        reg = ToolRegistry()
        register_builtin(reg)
        core = JarvisCore(reg, lambda _: True)
        result = core.handle('запусти первое видео')
        self.assertFalse(result.ok)
        self.assertIn('Сначала найди', result.text)

    def test_browser_macro_compiles_other_browser(self):
        with TemporaryDirectory() as tmp:
            reg = ToolRegistry()
            register_builtin(reg, working_directory=Path(tmp))
            core = JarvisCore(reg, lambda _: True)
            store = WorkflowStore(Path(tmp) / 'db.sqlite')
            try:
                service = WorkflowService(store, lambda: Tier.MAX, core)  # Firefox URL line exceeds PRO 20-char cap.
                steps = [i.step for i in service.program([
                    'открой YouTube в Firefox', 'найди там песня 67', 'запусти первое видео'], 'macro')]
                self.assertEqual([x.tool for x in steps],
                                 ['browser.open_url', 'browser.navigate_url', 'workflow.play_first_result'])
                self.assertEqual(steps[-1].args['browser'], 'firefox')
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
