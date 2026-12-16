"""Universal nested conditions, source-line jumps and optional visual state probes."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import Risk, ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import Param, ToolRegistry, ToolSpec
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore


class NestedScenarioTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.calls = []
        self.state = {}
        registry = ToolRegistry()
        register_builtin(registry, home=Path(tmp.name), working_directory=Path(tmp.name),
                         app_launcher=lambda app: self.calls.append(('launch',app)) or True)
        registry._tools['ui.element_state'] = ToolSpec(
            'ui.element_state', 'test UI state',
            (Param('element', str), Param('window', str, False, ''),
             Param('control_type', str, False, '')), Risk.SAFE,
            lambda element, window='', control_type='': self.probe(element, control_type))
        registry._tools['ui.click'] = ToolSpec(
            'ui.click', 'test click',
            (Param('element', str), Param('window', str, False, ''),
             Param('control_type', str, False, '')), Risk.SAFE,
            lambda element, window='', control_type='': self.calls.append(('click', element)) or ToolResult.success('click'))
        self.core = JarvisCore(registry, lambda _: Channel.UI)
        store = WorkflowStore(Path(tmp.name) / 'automations.db')
        self.addCleanup(store.close)
        self.service = WorkflowService(store, lambda: Tier.MAX, self.core)
        self.core.workflows = self.service

    def probe(self, element, kind):
        self.calls.append(('probe', element, kind))
        value = self.state.get(element)
        return (ToolResult.success('observed', exists=value) if value is not None else
                ToolResult.failure('ui_unconfirmed', 'Невозможно прочитать состояние окна'))

    def test_nested_else_and_click_infinitive(self):
        # User's screenshot failed to compile line with «нажать», not the nested if syntax.
        lines = [
            'если кнопка Подключить есть:',
            '  если приложение запущено:',
            '    пропусти',
            '  иначе:',
            '    нажать Подключить',
            '  конец',
            'иначе:',
            '  нажать Отключить',
            'конец',
        ]
        # Generic nested syntax; use supported app-running predicate variant.
        lines[1] = '  если блокнот запущен:'
        self.state['Подключить'] = False
        ident = self.service.save('', 'Nested', lines, kind='scenario')
        reply = self.service.run(ident)
        self.assertTrue(reply.ok, reply.message)
        self.assertIn(('click', 'Отключить'), self.calls)
        self.calls.clear()
        self.state['Подключить'] = True
        ident = self.service.save(ident, 'Nested', lines, kind='scenario')
        reply = self.service.run(ident)
        self.assertTrue(reply.ok, reply.message)
        self.assertNotIn(('click','Отключить'), self.calls)

    def test_noop_infinitive_in_nested_condition(self):
        # Both imperative and infinitive are legitimate user-authored actions;
        # only the selected nested branch should run.
        lines = [
            'если текст CONNECTED есть:',
            '  если кнопка Отключить есть:',
            '    пропустить',
            '  иначе:',
            '    нажми Подключить',
            '  конец',
            'иначе:',
            '  ничего не делать',
            'конец',
        ]
        program = self.service.program(lines, 'scenario')
        self.assertEqual(program[2].step.tool, 'workflow.noop')
        self.assertEqual(program[4].step.tool, 'workflow.noop')
        saved = self.service.save('', 'Nested Noop', lines, kind='scenario')
        self.state.update({'CONNECTED': True, 'Отключить': True})
        reply = self.service.run(saved)
        self.assertTrue(reply.ok, reply.message)
        self.assertNotIn(('click', 'Подключить'), self.calls)
        self.calls.clear()
        self.state['CONNECTED'] = False
        reply = self.service.run(saved)
        self.assertTrue(reply.ok, reply.message)
        self.assertNotIn(('click', 'Подключить'), self.calls)

    def test_eighteen_line_scenario_compiles_with_noop_infinitive(self):
        # A regression fixture from a user-created scenario. Production code
        # must not contain any application-specific template for this example.
        lines = [
            'открой Happ',
            'если текст CONNECTED в окне Happ есть:',
            '    нажми Отключить',
            'иначе:',
            '    если клаудфлэр запущен:',
            '        пропустить',
            '    иначе:',
            '        запустить клаудфлэр',
            '        подожди0.2 сек.',
            '        нажми подключить',
            '        подожди2.5 сек.',
            '    конец',
            'конец',
            'открой YouTube в Яндексе',
            'подожди0.4 сек.',
            'найди там песня 67',
            'подожди0.5 сек.',
            'запусти первое видео',
        ]
        program = self.service.program(lines, 'scenario')
        self.assertEqual(len(program), 14)
        noop = next(item for item in program if item.source_line == 6)
        self.assertEqual(noop.step.tool, 'workflow.noop')
        self.assertEqual(noop.requires, ((1, False), (3, True)))
        self.assertEqual(program[-1].step.tool, 'workflow.play_first_result')

    def test_noop_aliases_are_exact_and_do_not_swallow_actions(self):
        for command in ('пропусти', 'пропустить', 'пропуск', 'ничего не делай',
                        'ничего не делать', 'skip', 'skip step', 'no-op'):
            with self.subTest(command=command):
                program = self.service.program([command], 'macro')
                self.assertEqual(program[0].step.tool, 'workflow.noop')
        # A phrase that happens to begin with an alias isn't silently dropped.
        with self.assertRaises(ValueError):
            self.service.program(['пропусти и открой блокнот'], 'macro')

    def test_wait_without_space_after_verb(self):
        compiled = self.service.program(['подожди0.1 сек.', 'пропусти'], 'scenario')
        self.assertEqual(compiled[0].step.tool, 'workflow.delay')
        self.assertEqual(compiled[0].step.args['seconds'], 0.1)

    def test_positive_status_predicate(self):
        lines = ['если текст CONNECTED есть:', 'пропусти', 'иначе:', 'нажми Подключить', 'конец']
        ident = self.service.save('', 'Status', lines, kind='scenario')
        self.state['CONNECTED'] = True
        self.assertTrue(self.service.run(ident).ok)
        self.assertNotIn(('click', 'Подключить'), self.calls)
        self.assertIn(('probe', 'CONNECTED', 'text'), self.calls)
        self.calls.clear()
        self.state['CONNECTED'] = None
        self.assertFalse(self.service.run(ident).ok)
        self.assertNotIn(('click', 'Подключить'), self.calls)

    def test_goto_forward_and_back_from_a_selected_line(self):
        lines = ['перейди к шагу 3', 'открой блокнот', 'пропусти', 'открой калькулятор']
        ident = self.service.save('', 'Goto', lines, kind='macro')
        result = self.service.run(ident)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([t for t in self.calls if t[0]=='launch'], [('launch','calculator')])
        # App browser uses separate tool, not part of mock launch list.
        self.calls.clear()
        result = self.service.run(ident, start_line=2)
        self.assertTrue(result.ok, result.message)
        self.assertIn(('launch','notepad'), self.calls)

    def test_voice_resume_scenario_from_line(self):
        ident = self.service.save('', 'Геймерский режим', ['пропусти', 'открой блокнот', 'пропусти'], kind='scenario')
        self.assertTrue(self.service.is_run_request('запусти сценарий Геймерский режим с шага 2'))
        reply = self.core.handle('продолжи сценарий Геймерский режим с шага 2')
        self.assertTrue(reply.ok, reply.text)
        self.assertIn(('launch','notepad'), self.calls)
        statuses = [s['status'] for s in self.service.store.history()[0]['steps']]
        self.assertEqual(statuses[0], 'skipped')

    def test_backward_jump_is_bounded(self):
        ident = self.service.save('', 'Cycle', ['пропусти', 'перейди к шагу 1'], kind='macro')
        reply = self.service.run(ident)
        self.assertFalse(reply.ok)
        self.assertEqual(reply.error_code, 'workflow_cycle_limit')

    def test_jump_into_branch_requires_fresh_ui_state(self):
        lines = ['если кнопка Подключить есть:', 'нажми Подключить', 'иначе:', 'пропусти', 'конец']
        ident = self.service.save('', 'Branch', lines, kind='scenario')
        self.state['Подключить'] = True
        self.assertTrue(self.service.run(ident, start_line=2).ok)
        self.assertIn(('click', 'Подключить'), self.calls)
        self.calls.clear()
        self.state['Подключить'] = False
        reply = self.service.run(ident, start_line=2)
        self.assertFalse(reply.ok)
        self.assertEqual(reply.error_code, 'branch_unavailable')
        self.assertNotIn(('click', 'Подключить'), self.calls)
        self.calls.clear()
        self.state['Подключить'] = None
        reply = self.service.run(ident, start_line=2)
        self.assertFalse(reply.ok)
        self.assertEqual(reply.error_code, 'ui_unconfirmed')
        self.assertNotIn(('click', 'Подключить'), self.calls)

    def test_bad_jump_target_and_blank_marker(self):
        with self.assertRaisesRegex(ValueError, 'Строка 2'):
            self.service.program(['пропусти', 'перейди к шагу 19'], 'macro')
        with self.assertRaisesRegex(ValueError, 'нет исполняемого'):
            self.service.program(['если кнопка X есть:', 'перейди к шагу 3', 'иначе:', 'пропусти', 'конец'], 'scenario')


class VisualFallbackTests(unittest.TestCase):
    def test_custom_window_text_fallback_and_unknown(self):
        from jarvisai.ui_automation.windows import WindowsUIAutomation
        class Control:
            Name = 'Example App'
            NativeWindowHandle = 777
            ControlTypeName = 'WindowControl'
            AutomationId = ''
            IsOffscreen = False
            def GetChildren(self): return []
        class Api:
            def GetForegroundControl(self): return Control()
        with patch('jarvisai.ui_automation.windows.sys.platform','win32'):
            read = WindowsUIAutomation(automation=Api(), visual_text_reader=lambda hwnd, text: text == 'CONNECTED')
            self.assertTrue(read.element_state('CONNECTED', control_type='text').data['exists'])
            self.assertFalse(read.element_state('DISCONNECTED', control_type='text').data['exists'])
            read._visual_text_reader = lambda hwnd, text: None
            self.assertFalse(read.element_state('CONNECTED', control_type='text').ok)
            self.assertFalse(read.element_state('Подключить', control_type='button').ok)

if __name__ == '__main__': unittest.main()

class VisualWordBoundaryTests(unittest.TestCase):
    def test_connected_does_not_match_disconnected(self):
        from jarvisai.vision.visible_text import _norm
        import re
        phrase = re.compile(r"(?<!\w)" + re.escape(_norm('CONNECTED')) + r"(?!\w)")
        self.assertIsNone(phrase.search(_norm('DISCONNECTED')))
        self.assertIsNotNone(phrase.search(_norm('Status CONNECTED 00:00')))
