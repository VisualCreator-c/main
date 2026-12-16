"""Regression tests for the minimal, backward-compatible changes to chat/code_runner.py (Stage 6.4B)."""
import dataclasses
import inspect
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from jarvisai.chat import code_runner
from jarvisai.chat.code_runner import CodeRunResult, RestrictedPythonRunner


class RunnerRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis-runner-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.runner = RestrictedPythonRunner(self.tmp)

    def test_original_constructor_and_run_signature_still_work(self):
        self.assertEqual(self.runner.python_executable, sys.executable)
        res = self.runner.run("print('hi')")
        self.assertTrue(res.ok)
        self.assertEqual(res.output.strip(), "hi")
        self.assertEqual(res.workspace, str(self.tmp))
        self.assertFalse(res.duration_limited or res.cancelled)
        self.assertEqual(res.exit_code, 0)

    def test_result_dataclass_stays_compatible(self):
        old_style = CodeRunResult(True, "out", "", "ws", False)           # positional use as before
        self.assertEqual((old_style.ok, old_style.output, old_style.workspace), (True, "out", "ws"))
        self.assertFalse(old_style.cancelled)
        self.assertIsNone(old_style.exit_code)
        names = [f.name for f in dataclasses.fields(CodeRunResult)]
        self.assertEqual(names[:5], ["ok", "output", "error", "workspace", "duration_limited"])

    def test_ast_restrictions_are_unchanged(self):
        for code, fragment in (("import os", "Импорт запрещён"), ("x = ().__class__", "внутренним атрибутам"),
                               ("eval('1')", "запрещено"), ("class A: pass", "классов"),
                               ("print('{}'.format(1))", "format")):
            res = self.runner.run(code)
            self.assertFalse(res.ok, code)
            self.assertIn(fragment, res.error, code)

    def test_empty_and_oversized_code_messages_unchanged(self):
        self.assertEqual(self.runner.run("  ").error, "Код пустой")
        self.assertIn("слишком большой", self.runner.run("#" * 30_001).error)

    def test_timeout_still_reported(self):
        res = self.runner.run("while True:\n    pass", timeout_s=1)
        self.assertFalse(res.ok)
        self.assertTrue(res.duration_limited)
        self.assertIn("лимит времени", res.error)

    def test_workspace_open_is_still_confined(self):
        res = self.runner.run("open('inside.txt','w').write('1')\nprint(open('inside.txt').read())")
        self.assertTrue(res.ok, res.error)
        self.assertTrue((self.tmp / "inside.txt").exists())
        res = self.runner.run("open('../out.txt','w').write('1')")
        self.assertFalse(res.ok)
        self.assertFalse((self.tmp.parent / "out.txt").exists())

    def test_cancel_event_stops_the_child(self):
        event, started, holder = threading.Event(), [], {}
        thread = threading.Thread(target=lambda: holder.setdefault(
            "r", self.runner.run("while True:\n    pass", timeout_s=15, cancel_event=event,
                                 on_process=lambda p: started.append(p.pid))))
        thread.start()
        deadline = time.monotonic() + 5
        while not started and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.3)
        event.set()
        thread.join(8)
        self.assertFalse(thread.is_alive())
        self.assertTrue(holder["r"].cancelled)
        self.assertFalse(holder["r"].ok)
        self.assertFalse(holder["r"].duration_limited)

    def test_cancel_event_not_set_changes_nothing(self):
        res = self.runner.run("print(sum(range(10)))", cancel_event=threading.Event())
        self.assertTrue(res.ok)
        self.assertEqual(res.output.strip(), "45")

    def test_custom_interpreter_is_used(self):
        runner = RestrictedPythonRunner(self.tmp, python_executable=sys.executable)
        self.assertEqual(runner.python_executable, sys.executable)
        broken = RestrictedPythonRunner(self.tmp, python_executable=self.tmp / "no-such-python")
        res = broken.run("print(1)")
        self.assertFalse(res.ok)
        self.assertIn("Не удалось запустить Python", res.error)

    def test_child_is_still_isolated_and_uses_argument_list(self):
        source = inspect.getsource(code_runner)
        self.assertIn('[self.python_executable, "-I", "-S", "-c", _CHILD]', source)
        self.assertNotIn("shell=True", source)

    def test_chat_page_no_longer_calls_the_runner_directly(self):
        """Stage 6.4C superseded the 6.4B guard that pinned the old direct runner call in the chat page.

        The runner module itself is still guarded by the tests above; the page must now reach code execution
        only through the execution engine (via CodeChatController), never through RestrictedPythonRunner."""
        text = (Path(code_runner.__file__).parents[1] / "ui" / "pages" / "chat_page.py").read_text(encoding="utf-8")
        self.assertNotIn("RestrictedPythonRunner", text)
        self.assertNotIn("self.runner.run(", text)
        self.assertIn("CodeChatController", text)

if __name__ == "__main__":
    unittest.main()
