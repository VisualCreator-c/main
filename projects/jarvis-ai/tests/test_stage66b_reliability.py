"""6.6B regressions. Uses fake Windows APIs; no desktop actions or microphones."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from jarvisai.chat.dictation_diagnostics import DictationDiagnostics, LIMIT
from jarvisai.core.types import ResultStatus, ToolResult
from jarvisai.tools.builtin import _close_named_app
from tests.test_stage64e_windows import FakeApi, W, manager, build_core


class WindowReliabilityTests(unittest.TestCase):
    def test_named_close_uses_shared_manager(self):
        api = FakeApi([W(1, 'Discord', 'discord.exe', minimized=True), W(2, 'Notes', 'notepad.exe', foreground=True)])
        self.assertEqual(_close_named_app('discord', window_manager=manager(api)).status, ResultStatus.SUCCESS)
        self.assertEqual(api.log, [('close', 1)])

    def test_known_app_does_not_match_document_title(self):
        api = FakeApi([W(2, 'Discord setup guide', 'notepad.exe')])
        for action in ('close', 'minimize', 'focus'):
            self.assertEqual(manager(api).act(action, 'discord').code, 'not_found')
        self.assertEqual(api.log, [])

    def test_store_host_needs_matching_title_ru_en(self):
        for title in ('Calculator', 'Калькулятор'):
            api = FakeApi([W(1, 'Photos', 'applicationframehost.exe')])
            self.assertEqual(manager(api).act('close', 'calculator').code, 'not_found')
            api.wins.append(W(2, title, 'applicationframehost.exe'))
            self.assertTrue(manager(api).act('close', 'calculator').ok)
            self.assertEqual(api.log, [('close', 2)])

    def test_generic_launcher_is_not_browser(self):
        api = FakeApi([W(1, 'Game launcher', 'launcher.exe')])
        self.assertEqual(manager(api).act('close', 'browser').code, 'not_found')

    def test_generic_minecraft_exe_requires_launcher_path(self):
        api = FakeApi([W(1, 'Minecraft', 'minecraft.exe', exe_path=r'C:\Games\Minecraft.exe'),
                       W(2, 'Minecraft', 'minecraft.exe', exe_path=r'C:\Minecraft Launcher\Minecraft.exe')])
        self.assertTrue(manager(api).act('close', 'minecraft_launcher').ok)
        self.assertEqual(api.log, [('close', 2)])

    def test_reused_handle_stops_action(self):
        class Reused(FakeApi):
            def get_info(self, hwnd):
                return replace(super().get_info(hwnd), pid=999)
        api = Reused([W(1, 'Discord', 'discord.exe')])
        self.assertEqual(manager(api).act('close', 'discord').code, 'gone')
        self.assertEqual(api.log, [])

    def test_focus_requires_observed_foreground(self):
        class Lying(FakeApi):
            def focus(self, hwnd):
                return True
        self.assertEqual(manager(Lying([W(1, 'Discord', 'discord.exe')])).act('focus', 'discord').code, 'focus_denied')

    def test_delayed_minimize(self):
        class Delayed(FakeApi):
            def show(self, hwnd, cmd):
                self.pending = hwnd
            def tick(self, _):
                self.wins = [replace(w, minimized=w.hwnd == self.pending) for w in self.wins]
        from jarvisai.winctl.manager import WindowManager
        api = Delayed([W(1, 'Discord', 'discord.exe')])
        self.assertTrue(WindowManager(api, sleep=api.tick).act('minimize', 'discord').ok)

    def test_restore_maximized_no_effect(self):
        class NoEffect(FakeApi):
            def show(self, hwnd, cmd):
                self.log.append(('show', hwnd, cmd))
        self.assertEqual(manager(NoEffect([W(1, 'Discord', 'discord.exe', maximized=True)])).act('restore', 'discord').code,
                         'no_effect')

    def test_pending_close_stops_chain(self):
        api = FakeApi([W(1, 'Discord', 'discord.exe'), W(2, 'Steam', 'steam.exe')], ignore_close=True)
        core, _ = build_core(api)
        result = core.handle('закрой Discord затем сверни Steam')
        self.assertFalse(result.ok)
        self.assertEqual(result.results[-1].status, ResultStatus.UNCONFIRMED)
        self.assertEqual(api.log, [('close', 1)])

    def test_ambiguity_number_resumes_chain(self):
        api = FakeApi([W(1, 'Notes - Notepad', 'notepad.exe'), W(2, 'Other - Notepad', 'notepad.exe', z=1),
                       W(3, 'Discord', 'discord.exe')])
        core, _ = build_core(api)
        reply = core.handle('закрой окно блокнот затем сверни Discord')
        self.assertTrue(reply.needs_input)
        self.assertIn('1.', reply.text)
        self.assertTrue(core.handle('несуществующий вариант').needs_input)
        self.assertEqual(api.log, [])
        reply = core.handle('2')
        self.assertTrue(reply.ok, reply.text)
        self.assertIn(('close', 2), api.log)
        self.assertTrue(any(a[:2] == ('show', 3) for a in api.log))

    def test_duplicate_titles_select_by_identity(self):
        api = FakeApi([W(1, 'Notes', 'notepad.exe'), W(2, 'Notes', 'notepad.exe')])
        core, _ = build_core(api)
        self.assertTrue(core.handle('закрой окно блокнот').needs_input)
        self.assertTrue(core.handle('Notes').needs_input)
        self.assertTrue(core.handle('1').ok)
        self.assertEqual(api.log, [('close', 1)])

    def test_selection_never_rematches_other_application(self):
        api = FakeApi([W(1, 'Notes', 'notepad.exe'), W(2, 'Other', 'notepad.exe')])
        core, _ = build_core(api)
        self.assertTrue(core.handle('закрой окно блокнот').needs_input)
        api.wins = [W(1, 'Notes', 'discord.exe'), W(2, 'Other', 'notepad.exe')]
        self.assertFalse(core.handle('1').ok)
        self.assertEqual(api.log, [])

    def test_reference_expiry_and_unknown_reference(self):
        api = FakeApi([W(1, 'Notes', 'notepad.exe'), W(2, 'Other', 'notepad.exe')])
        m = manager(api)
        with patch('jarvisai.winctl.manager.time.monotonic', return_value=0):
            choice = m.act('close', 'notepad').candidate_targets[0]
        with patch('jarvisai.winctl.manager.time.monotonic', return_value=301):
            self.assertEqual(m.act('close', choice).code, 'gone')
        self.assertEqual(m.act('close', 'window-ref:missing').code, 'gone')
        self.assertEqual(api.log, [])

    def test_current_close_waits_for_actual_disappearance(self):
        api = FakeApi([W(1, 'Notes', 'notepad.exe', foreground=True)], ignore_close=True)
        result = manager(api).act_current('close')
        self.assertFalse(result.ok)
        self.assertEqual(result.code, 'pending')

    def test_browser_close_blocked_when_window_waits_for_confirmation(self):
        from jarvisai.tools.builtin import register_builtin
        from jarvisai.tools.registry import ToolRegistry
        api = FakeApi([W(1, 'Browser', 'chrome.exe', foreground=True)], ignore_close=True)
        reg = ToolRegistry()
        register_builtin(reg, browser_check=lambda: True, window_manager=manager(api))
        self.assertEqual(reg.get('browser.close_window').handler().status, ResultStatus.UNCONFIRMED)


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'diagnostics.json'
        self.now = 10.0
        self.diag = DictationDiagnostics(self.path, clock=lambda: self.now)

    def test_text_not_stored(self):
        session = self.diag.begin('jarvis-nano', 'free')
        self.diag.progress(session, 'private speech', .6)
        self.now += 2
        self.diag.finish(session, 'private speech', '')
        row = json.loads(self.path.read_text())['sessions'][-1]
        self.assertEqual((row['peak_level'], row['elapsed_ms'], row['final_chars']), (.6, 2000, len('private speech')))
        self.assertEqual(row['stage'], 'recognized')
        self.assertNotIn('private speech', self.path.read_text())

    def test_tiers_have_identical_states(self):
        for model, tier in [('jarvis-nano', 'free'), ('jarvis-lite', 'pro'), ('jarvis-pro', 'max')]:
            session = self.diag.begin(model, tier)
            self.diag.finish(session, '', 'no_speech')
            self.assertEqual(self.diag.records[-1]['stage'], 'capture_failed')
            self.diag.mark(session, 'generation_failed', 'oom')
            self.assertEqual(self.diag.records[-1]['outcome'], 'oom')

    def test_bounded_history_survives_restart(self):
        for _ in range(LIMIT + 2): self.diag.begin('jarvis-nano', 'free')
        self.assertEqual(len(self.diag.records), LIMIT)
        self.assertEqual(len(DictationDiagnostics(self.path).records), LIMIT)

    def test_stale_session_ignored(self):
        self.diag.begin('jarvis-pro', 'max')
        self.diag.mark('expired', 'generation_failed')
        self.assertEqual(self.diag.records[-1]['stage'], 'capture')

    def test_level_bounds(self):
        session = self.diag.begin('jarvis-nano', 'free')
        for level in (float('nan'), -.1, 2): self.diag.progress(session, '', level)
        self.assertEqual(self.diag.records[-1]['peak_level'], 1)

    def test_storage_failure_nonfatal(self):
        with patch('pathlib.Path.write_text', side_effect=PermissionError):
            session = self.diag.begin('jarvis-nano', 'free'); self.diag.finish(session, 'hello', '')
        self.assertEqual(self.diag.records[-1]['stage'], 'recognized')

    def test_corrupt_file_recovers(self):
        self.path.write_text('{')
        self.assertEqual(DictationDiagnostics(self.path).records, [])

    def test_generation_model_can_differ_from_capture_model(self):
        session = self.diag.begin('jarvis-nano', 'free')
        self.diag.finish(session, 'hello', '')
        self.diag.generation(session, 'jarvis-lite', 'pro')
        row = self.diag.records[-1]
        self.assertEqual((row['model'], row['tier']), ('jarvis-nano', 'free'))
        self.assertEqual((row['generation_model'], row['generation_tier']), ('jarvis-lite', 'pro'))

    def test_invalid_record_is_ignored(self):
        self.path.write_text(json.dumps({'sessions': [{'id': [], 'stage': 'capture'}, {'id': 'x', 'stage': {}}]}))
        restored = DictationDiagnostics(self.path)
        restored.begin('jarvis-nano', 'free')
        self.assertEqual(len(restored.records), 1)

    def test_normalized_result_status(self):
        for code, status in [('not_found', 'NOT_FOUND'), ('ambiguous', 'AMBIGUOUS'), ('access_denied', 'DENIED'),
                             ('cancelled', 'CANCELLED'), ('close_not_confirmed', 'UNCONFIRMED'),
                             ('invalid_args', 'INVALID'), ('not_supported', 'UNSUPPORTED'), ('tool_error', 'FAILED')]:
            self.assertEqual(ToolResult.failure(code).status.value, status)
        self.assertEqual(ToolResult.success().status.value, 'SUCCESS')
