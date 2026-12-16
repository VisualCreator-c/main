"""Behavior regressions: referents and browser keys cannot target unrelated apps."""
from dataclasses import replace
import unittest
from unittest.mock import patch
from jarvisai.core.types import ToolResult

from jarvisai.agent.core import JarvisCore
from jarvisai.security.policy import Channel
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.winctl.api import SW_MINIMIZE, SW_RESTORE
from tests.test_stage64e_windows import FakeApi, W, build_core, manager


class ContextTargetsTests(unittest.TestCase):
    def test_pronouns_follow_named_window_in_ru_and_en(self):
        for initial, minimize, restore in [
            ('Переключись на Discord', 'сверни его', 'восстанови его'),
            ('Focus Discord', 'minimize it', 'restore it'),
        ]:
            with self.subTest(initial=initial):
                api = FakeApi([W(1, 'Discord', 'discord.exe'), W(2, 'Notes', 'notepad.exe', foreground=True)])
                core, _ = build_core(api)
                for phrase in (initial, minimize, restore):
                    self.assertTrue(core.handle(phrase).ok, phrase)
                self.assertIn(('show', 1, SW_MINIMIZE), api.log)
                self.assertIn(('show', 1, SW_RESTORE), api.log)
                self.assertFalse(any(action[1] == 2 for action in api.log))

    def test_unknown_pronoun_asks_and_does_not_touch_foreground(self):
        for phrase in ('сверни его', 'восстанови его', 'закрой его', 'minimize it', 'restore it', 'close it'):
            with self.subTest(phrase=phrase):
                api = FakeApi([W(1, 'Notes', 'notepad.exe', foreground=True, minimized='restore' in phrase or 'восстанови' in phrase)])
                core, _ = build_core(api)
                reply = core.handle(phrase)
                self.assertTrue(reply.needs_input, reply.text)
                self.assertEqual(api.log, [])
                self.assertEqual(core.dialogue.pending.slot, 'app')
                # app.close has a separate legacy executor, tested elsewhere.
                if 'close' not in phrase and 'закрой' not in phrase:
                    reply = core.handle('блокнот')
                    self.assertTrue(reply.ok, reply.text)
                    self.assertEqual(api.log[-1][1], 1)

    def test_explicit_current_window_does_not_reuse_old_app(self):
        api = FakeApi([W(1, 'Discord', 'discord.exe'), W(2, 'Notes', 'notepad.exe', foreground=True)])
        core, _ = build_core(api)
        self.assertTrue(core.handle('сверни Discord').ok)
        with patch('jarvisai.tools.builtin._window_action', return_value=ToolResult.success('minimized')) as active:
            reply = core.handle('сверни окно')
        self.assertTrue(reply.ok, reply.text)
        active.assert_called_once_with('minimize', None)
        self.assertEqual(api.log[-1], ('show', 1, SW_MINIMIZE))

    def test_close_minimized_browser_clears_context(self):
        api = FakeApi([W(1, 'Browser', 'chrome.exe', minimized=True), W(2, 'Notes', 'notepad.exe', foreground=True)])
        core, _ = build_core(api, launcher=lambda _: True)
        self.assertTrue(core.handle('открой браузер').ok)
        self.assertTrue(core.handle('закрой его').ok)
        self.assertIn(('close', 1), api.log)
        self.assertIsNone(core.dialogue.last_app)
        api.log.clear()
        self.assertTrue(core.handle('закрой его').needs_input)
        self.assertEqual(api.log, [])

    def test_failed_named_action_does_not_replace_context(self):
        api = FakeApi([W(1, 'Discord', 'discord.exe')])
        core, _ = build_core(api)
        self.assertTrue(core.handle('сверни Discord').ok)
        self.assertFalse(core.handle('сверни Steam').ok)
        self.assertTrue(core.handle('восстанови его').ok)
        self.assertEqual(api.log[-1], ('show', 1, SW_RESTORE))


class FocusApi(FakeApi):
    def focus(self, hwnd):
        if self.get_info(hwnd).minimized:
            self.show(hwnd, SW_RESTORE)
        result = super().focus(hwnd)
        if result:
            self.wins = [replace(w, foreground=w.hwnd == hwnd) for w in self.wins]
        return result


class BrowserTargetTests(unittest.TestCase):
    def make_core(self, api, check=None):
        keys = []
        reg = ToolRegistry()
        register_builtin(reg, window_manager=manager(api),
                         browser_check=check or (lambda: any(w.foreground and w.process == 'chrome.exe' for w in api.wins)),
                         keyboard_sender=lambda value: keys.append(value) or True)
        return JarvisCore(reg, lambda _: Channel.UI), keys

    def test_tab_commands_restore_and_focus_minimized_browser(self):
        for phrase, expected in [('новая вкладка', ['ctrl', 't']), ('закрой вкладку', ['ctrl', 'w'])]:
            with self.subTest(phrase=phrase):
                api = FocusApi([W(1, 'Browser', 'chrome.exe', minimized=True), W(2, 'Notes', 'notepad.exe', foreground=True)])
                core, keys = self.make_core(api)
                reply = core.handle(phrase)
                self.assertTrue(reply.ok, reply.text)
                self.assertIn(('show', 1, SW_RESTORE), api.log)
                self.assertIn(('focus', 1), api.log)
                self.assertEqual(keys, [expected])

    def test_no_browser_never_sends_shortcut_to_other_app(self):
        api = FocusApi([W(2, 'Chrome browser notes', 'notepad.exe', foreground=True)])
        core, keys = self.make_core(api)
        self.assertFalse(core.handle('закрой вкладку').ok)
        self.assertEqual(keys, [])
        self.assertEqual(api.log, [])

    def test_denied_focus_never_sends_shortcut(self):
        api = FocusApi([W(1, 'Browser', 'chrome.exe'), W(2, 'Notes', 'notepad.exe', foreground=True)], focus_result=False)
        core, keys = self.make_core(api)
        self.assertFalse(core.handle('новая вкладка').ok)
        self.assertEqual(keys, [])

    def test_false_positive_focus_is_checked_again(self):
        api = FocusApi([W(1, 'Browser', 'chrome.exe')])
        core, keys = self.make_core(api, check=lambda: False)
        self.assertFalse(core.handle('новая вкладка').ok)
        self.assertEqual(keys, [])


if __name__ == '__main__':
    unittest.main()
