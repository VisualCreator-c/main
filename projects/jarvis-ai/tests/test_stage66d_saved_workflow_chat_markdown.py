"""Regression: UI workflow invocation and Markdown conversation history.

Non-Qt structural tests run on Linux; Windows Qt integration is separately tested on device.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import ast
import unittest

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.registry import ToolRegistry
from jarvisai.workflows.store import WorkflowStore
from jarvisai.workflows.service import WorkflowService

ROOT = Path(__file__).resolve().parents[1] / 'src' / 'jarvisai'


class ChatAutomationAndMarkdownTests(unittest.TestCase):
    def test_chat_handles_explicit_workflow_commands_not_free_text(self):
        with TemporaryDirectory() as tmp:
            store = WorkflowStore(Path(tmp) / 'workflows.db')
            try:
                core = JarvisCore(ToolRegistry(), lambda _: Channel.UI)
                service = WorkflowService(store, lambda: Tier.MAX, core)
                core.workflows = service
                service.save('', 'Геймерский режим', ['пропусти'], kind='scenario')
                self.assertTrue(service.is_run_request('запусти сценарий Геймерский режим'))
                self.assertTrue(service.is_run_request('запусти Геймерский режим'))
                self.assertFalse(service.is_run_request('объясни что такое сценарий'))
                self.assertFalse(service.is_run_request('напиши макрос для автоматизации'))
                self.assertTrue(core.handle('запусти сценарий Геймерский режим').ok)
                self.assertEqual(store.history()[0]['status'], 'success')
            finally:
                store.close()

    def test_chat_source_uses_same_core_runner_and_no_llm_hallucinated_success(self):
        source = (ROOT / 'ui' / 'pages' / 'chat_page.py').read_text(encoding='utf-8')
        main = (ROOT / 'ui' / 'main_window.py').read_text(encoding='utf-8')
        self.assertIn('self._workflow_runner.submit(text, self._on_workflow_reply)', source)
        self.assertIn('self.chat.set_workflow_runner(service, runner)', main)
        self.assertIn('if self._is_workflow_request(text):', source)
        self.assertIn('persist=False, remember=False, kind=KIND_SERVICE', source)

    def test_chat_markdown_rendering_does_not_overwrite_message_kind(self):
        source = (ROOT / 'ui' / 'pages' / 'chat_page.py').read_text(encoding='utf-8')
        # The old implementation reused `kind` for both the saved message
        # type and the code/text segment, so it disabled Markdown and corrupted
        # the stored assistant message type.
        fn = next(n for n in ast.walk(ast.parse(source))
                  if isinstance(n, ast.FunctionDef) and n.name == '_append_message')
        loops = [n for n in ast.walk(fn) if isinstance(n, ast.For)
                 and isinstance(n.iter, ast.Call)
                 and isinstance(n.iter.func, ast.Name)
                 and n.iter.func.id == 'split_message_segments']
        self.assertEqual(len(loops), 1)
        self.assertEqual(loops[0].target.elts[0].id, 'segment_kind')
        self.assertIn('markdown = role == "assistant" and kind == KIND_CHAT', source)
        self.assertIn('self._history.add_chat_message(role, text, kind,', source)

    def test_workflow_remains_plan_restricted(self):
        with TemporaryDirectory() as tmp:
            store = WorkflowStore(Path(tmp) / 'w.db')
            try:
                core = JarvisCore(ToolRegistry(), lambda _: Channel.UI)
                plan = [Tier.MAX]
                service = WorkflowService(store, lambda: plan[0], core)
                core.workflows = service
                service.save('', 'Геймерский режим', ['пропусти'], kind='scenario')
                plan[0] = Tier.FREE
                self.assertFalse(core.handle('запусти сценарий Геймерский режим').ok)
                self.assertEqual(store.history(), [])
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
