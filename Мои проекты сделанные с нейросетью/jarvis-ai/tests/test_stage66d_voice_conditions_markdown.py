"""Regression tests for named voice workflows, safe UI predicates and LLM Markdown."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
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


class VoiceScenarioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []
        self.state = True
        self.registry = ToolRegistry()
        register_builtin(self.registry, home=Path(self.tmp.name), working_directory=Path(self.tmp.name),
                         app_launcher=lambda app: self.calls.append(('app', app)) or True)
        self.registry._tools['ui.element_state'] = ToolSpec(
            'ui.element_state', 'mock observed state',
            (Param('element', str), Param('window', str, False, ''),
             Param('control_type', str, False, '')), Risk.SAFE,
            lambda element, window='', control_type='': self.check_state(element, window))
        self.registry._tools['ui.click'] = ToolSpec(
            'ui.click', 'mock click', (Param('element', str), Param('window', str, False, ''),
                                    Param('control_type', str, False, '')), Risk.SAFE,
            lambda element, window='', control_type='': self.calls.append(('click', element)) or ToolResult.success('clicked'))
        self.core = JarvisCore(self.registry, lambda _: Channel.UI)
        self.store = WorkflowStore(Path(self.tmp.name) / 'workflows.db')
        self.addCleanup(self.store.close)
        self.service = WorkflowService(self.store, lambda: Tier.MAX, self.core)
        self.core.workflows = self.service

    def check_state(self, element, window):
        self.calls.append(('probe', element, window))
        if self.state is None:
            return ToolResult.failure('ui_unconfirmed', 'Дерево окна недоступно')
        return ToolResult.success('checked', exists=self.state)

    def test_voice_start_variants_same_saved_scenario(self):
        self.service.save('', 'Геймерский режим', ['пропусти'], kind='scenario')
        for utterance in (
            'Джарвис, запусти геймерский режим',
            'запусти мой сценарий Геймерский режим',
            'выполни сценарий геймерский режим',
            'включи мой геймерский режим',
            'запусти сценарий Геймерский режим',
        ):
            with self.subTest(utterance=utterance):
                self.assertTrue(self.service.is_run_request(utterance))
                reply = self.core.handle(utterance)
                self.assertTrue(reply.ok, reply.text)
        self.assertFalse(self.service.is_run_request('запусти блокнот'))
        self.assertFalse(self.core.handle('запусти сценарий неизвестный режим').ok)

    def test_branch_ignores_noop_and_uses_actual_ui_state(self):
        commands = ['если кнопка Подключить есть:', 'нажми Подключить',
                    'иначе:', 'пропусти', 'конец']
        self.service.save('', 'Условная проверка', commands, kind='scenario')
        self.state = True
        self.assertTrue(self.core.handle('запусти сценарий Условная проверка').ok)
        self.assertIn(('click', 'Подключить'), self.calls)
        self.calls.clear()
        self.state = False
        self.assertTrue(self.core.handle('запусти сценарий Условная проверка').ok)
        self.assertNotIn(('click', 'Подключить'), self.calls)
        self.assertIn(('probe', 'Подключить', ''), self.calls)

    def test_absence_condition_is_explicit_not_inferred_connection(self):
        commands = ['если кнопки Подключить нет:', 'пропусти', 'иначе:', 'нажми Подключить', 'конец']
        self.service.save('', 'Проверка отсутствия', commands, kind='scenario')
        self.state = False
        self.assertTrue(self.core.handle('запусти Проверка отсутствия').ok)
        self.assertEqual([c for c in self.calls if c[0] == 'click'], [])
        self.calls.clear()
        self.state = True
        self.assertTrue(self.core.handle('запусти Проверка отсутствия').ok)
        self.assertIn(('click', 'Подключить'), self.calls)

    def test_unknown_ui_state_never_selects_else_branch(self):
        commands = ['если кнопка Подключить есть:', 'пропусти', 'иначе:', 'нажми Подключить', 'конец']
        self.service.save('', 'Нет данных', commands, kind='scenario')
        self.state = None
        reply = self.core.handle('запусти сценарий Нет данных')
        self.assertFalse(reply.ok)
        self.assertEqual([c for c in self.calls if c[0] == 'click'], [])

    def test_user_named_window_and_unrecognized_condition(self):
        program = self.service.program(['если кнопка Save в окне Editor есть:',
                                        'пропусти', 'конец'], 'scenario')
        self.assertEqual(program[0].step.tool, 'ui.element_state')
        self.assertEqual(program[0].step.args, {'element':'Save', 'window':'Editor', 'control_type':'button'})
        with self.assertRaisesRegex(ValueError, 'Строка 1'):
            self.service.program(['если приложение подключено:', 'пропусти', 'конец'], 'scenario')


class _Control:
    def __init__(self, name='', children=(), offscreen=False, err=False):
        self.Name = name
        self.AutomationId = ''
        self.ControlTypeName = 'ButtonControl' if name else 'WindowControl'
        self.IsOffscreen = offscreen
        self._children = children
        self.err = err

    def GetChildren(self):
        if self.err:
            raise OSError('UIA tree not readable')
        return self._children


class ElementStateTests(unittest.TestCase):
    def read(self, children, *, broken=False):
        from jarvisai.ui_automation.windows import WindowsUIAutomation
        root = _Control(children=children, err=broken)
        api = type('API', (), {'GetForegroundControl': lambda self: root})()
        return WindowsUIAutomation(automation=api)

    def test_present_absent_offscreen_and_unreadable(self):
        with patch('jarvisai.ui_automation.windows.sys.platform', 'win32'):
            self.assertTrue(self.read([_Control('Connect')]).element_state('Connect').data['exists'])
            self.assertFalse(self.read([_Control('Other')]).element_state('Connect').data['exists'])
            self.assertFalse(self.read([]).element_state('Connect').ok)
            self.assertFalse(self.read([_Control('Connect', offscreen=True)]).element_state('Connect').data['exists'])
            unknown = self.read([], broken=True).element_state('Connect')
            self.assertFalse(unknown.ok)
            self.assertFalse(self.read([_Control('Connect'), _Control('Connect')]).element_state('Connect').ok)


class ChatFormattingTests(unittest.TestCase):
    def test_reply_uses_markdown_only_for_llm_chat(self):
        source = Path(__file__).resolve().parents[1] / 'src/jarvisai/ui/pages/chat_page.py'
        content = source.read_text(encoding='utf-8')
        self.assertIn('markdown = role == "assistant" and kind == KIND_CHAT', content)
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtWidgets import QApplication, QLabel
        except ImportError:
            self.skipTest('PySide6 unavailable on Linux; GUI render still requires Windows check')
        import PySide6
        if not getattr(PySide6, "__version__", ""):
            self.skipTest("Qt text-format rendering requires real PySide6; fake_qt has no formatting engine")
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        app = QApplication.instance() or QApplication([])
        from jarvisai.ui.pages.chat_page import MessageText
        text = "**тест** " + "abc123" * 150
        for markdown in (False, True):
            widget = MessageText(text, markdown=markdown)
            widget.resize(260, widget.height())
            widget.show()
            app.processEvents()
            self.assertEqual(widget.toPlainText(), text.replace("**", "") if markdown else text)
            self.assertEqual(widget.horizontalScrollBar().maximum(), 0)
            self.assertEqual(widget.verticalScrollBar().maximum(), 0)
            widget.close()
        self.assertIsNotNone(app)

    def test_new_fenced_code_row_renders_full_lines_after_resize(self):
        import PySide6
        if not getattr(PySide6, "__version__", ""):
            self.skipTest("needs real Qt")
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget
        from jarvisai.ui.pages.chat_page import MessageText

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        host = QWidget()
        layout = QVBoxLayout(host)
        host.resize(440, 280)
        host.show()
        code = "jarvis core disable <имя_функции>\nprint('abc' * 40)"
        widget = MessageText(code, code=True)
        layout.addWidget(widget)
        for width in (440, 126, 800):
            host.resize(width, 280)
            QTest.qWait(30)
            self.assertEqual(widget.toPlainText(), code)
            self.assertGreaterEqual(widget.viewport().height(), widget.document().size().height())
            self.assertEqual(widget.verticalScrollBar().maximum(), 0)
        host.close()
        self.assertIsNotNone(app)

if __name__ == '__main__':
    unittest.main()
