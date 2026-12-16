import os
import threading
import time
import unittest

import psutil

from jarvisai.chat.code_recognition.models import CodeLanguage as L
from jarvisai.execution import ErrorCode, ExecutionStatus
from tests.exec_helpers import EngineCase


class _Both:
    """Mixin: each test runs for Python and JavaScript through the same API."""
    PROGRAMS = {
        L.PYTHON: dict(ok="print('hello', 1 + 1)", err="raise ValueError('boom')",
                       loop="while True:\n    pass", flood="print('x' * 100000)", sleepy="while True:\n    pass"),
        L.JAVASCRIPT: dict(ok="console.log('hello', 1 + 1)", err="console.error('bad'); process.exit(3)",
                           loop="while (true) {}", flood="console.log('x'.repeat(100000))",
                           sleepy="setInterval(() => {}, 1000)"),
    }


class ExecutionTests(EngineCase, _Both):
    def test_successful_execution_and_stdout(self):
        for lang in (L.PYTHON, L.JAVASCRIPT):
            with self.subTest(lang=lang.value):
                self.need(lang)
                res = self.run_approved(self.PROGRAMS[lang]["ok"], lang)
                self.assertTrue(res.success, res.error)
                self.assertEqual(res.status, ExecutionStatus.SUCCESS)
                self.assertEqual(res.stdout.strip(), "hello 2")
                self.assertEqual(res.exit_code, 0)
                self.assertTrue(res.started)
                self.assertFalse(res.timed_out or res.cancelled)
                self.assertGreater(res.duration_s, 0)
                self.assertEqual(res.runtime_id, "python" if lang is L.PYTHON else "node")

    def test_standard_error_is_separate(self):
        self.need(L.JAVASCRIPT)
        res = self.run_approved("console.log('out'); console.error('err');", L.JAVASCRIPT)
        self.assertTrue(res.success)
        self.assertEqual((res.stdout.strip(), res.stderr.strip()), ("out", "err"))
        self.need(L.PYTHON)
        res = self.run_approved("print('out')\nraise ValueError('boom')", L.PYTHON)
        self.assertFalse(res.success)
        self.assertEqual(res.stdout.strip(), "out")
        self.assertIn("ValueError: boom", res.stderr)

    def test_nonzero_exit_code_and_runtime_error(self):
        self.need(L.JAVASCRIPT)
        res = self.run_approved("console.error('bad'); process.exit(3)", L.JAVASCRIPT)
        self.assertEqual((res.status, res.exit_code), (ExecutionStatus.FAILED, 3))
        self.assertEqual(res.error.code, ErrorCode.RUNTIME_ERROR)
        self.assertIn("code 3", res.error.message)
        self.assertIn("bad", res.stderr)
        self.need(L.PYTHON)
        res = self.run_approved("raise ValueError('boom')", L.PYTHON)
        self.assertEqual(res.status, ExecutionStatus.FAILED)
        self.assertEqual(res.exit_code, 1)                 # synthesised: the runner reports exceptions via JSON
        self.assertEqual(res.error.code, ErrorCode.RUNTIME_ERROR)

    def test_timeout(self):
        for lang in (L.PYTHON, L.JAVASCRIPT):
            with self.subTest(lang=lang.value):
                self.need(lang)
                started = time.monotonic()
                res = self.run_approved(self.PROGRAMS[lang]["loop"], lang, timeout_s=1)
                self.assertLess(time.monotonic() - started, 6)
                self.assertEqual(res.status, ExecutionStatus.TIMEOUT)
                self.assertTrue(res.timed_out)
                self.assertFalse(res.success)
                self.assertEqual(res.error.code, ErrorCode.TIMEOUT)
                self.assertEqual(self.leftovers(), [])

    def test_timeout_is_clamped(self):
        req = self.request("print(1)", timeout_s=9999)
        self.assertEqual(req.effective_timeout, 15.0)
        self.assertEqual(self.request("print(1)", timeout_s=0.01).effective_timeout, 1.0)
        self.assertEqual(self.request("print(1)", output_limit=10**9).effective_output_limit, 160_000)

    def test_output_truncation(self):
        for lang in (L.PYTHON, L.JAVASCRIPT):
            with self.subTest(lang=lang.value):
                self.need(lang)
                res = self.run_approved(self.PROGRAMS[lang]["flood"], lang, output_limit=2000)
                self.assertTrue(res.success)
                self.assertTrue(res.stdout_truncated)
                self.assertEqual(len(res.stdout), 2000)
                self.assertFalse(res.stderr_truncated)

    def test_untruncated_output_is_complete(self):
        self.need(L.JAVASCRIPT)
        res = self.run_approved("console.log('y'.repeat(500))", L.JAVASCRIPT, output_limit=2000)
        self.assertFalse(res.stdout_truncated)
        self.assertEqual(len(res.stdout.strip()), 500)

    def test_cancellation(self):
        for lang in (L.PYTHON, L.JAVASCRIPT):
            with self.subTest(lang=lang.value):
                self.need(lang)
                req = self.request(self.PROGRAMS[lang]["sleepy"], lang, timeout_s=15)
                handle = self.engine.start(req, self.engine.approvals.issue(req))
                deadline = time.monotonic() + 5
                while not self.engine.is_running(handle.execution_id) and time.monotonic() < deadline:
                    time.sleep(0.01)
                time.sleep(0.4)                                   # let the child start
                self.assertTrue(handle.cancel())
                self.assertTrue(handle.wait(8))
                res = handle.result
                self.assertEqual(res.status, ExecutionStatus.CANCELLED)
                self.assertTrue(res.cancelled)
                self.assertFalse(res.timed_out)
                self.assertLess(res.duration_s, 8)
                self.assertEqual(res.error.code, ErrorCode.CANCELLED)
                self.assertIs(self.engine.get_result(handle.execution_id), res)
                self.assertFalse(self.engine.is_running(handle.execution_id))
                self.assertEqual(self.leftovers(), [])

    def test_cancel_unknown_or_finished_execution(self):
        self.assertFalse(self.engine.cancel("does-not-exist"))
        res = self.run_approved("print(1)")
        self.assertFalse(self.engine.cancel(res.execution_id))

    def test_process_is_gone_after_timeout_and_cancel(self):
        self.need(L.JAVASCRIPT)
        pids = []
        backend = self.engine.registry.backend(L.JAVASCRIPT)
        original = backend.execute

        def spy(request, runtime, run_dir, cancel_event, **kw):
            import jarvisai.execution.backends as b
            real = b.run_controlled

            def wrapped(argv, **k):
                inner = k.get("popen")
                import subprocess
                def popen(*a, **kk):
                    p = subprocess.Popen(*a, **kk)
                    pids.append(p.pid)
                    return p
                k["popen"] = popen
                return real(argv, **k)
            b.run_controlled = wrapped
            try:
                return original(request, runtime, run_dir, cancel_event, **kw)
            finally:
                b.run_controlled = real
        backend.execute = spy
        self.addCleanup(setattr, backend, "execute", original)
        res = self.run_approved("while (true) {}", L.JAVASCRIPT, timeout_s=1)
        self.assertTrue(res.timed_out)
        self.assertEqual(len(pids), 1)
        time.sleep(0.2)
        self.assertFalse(psutil.pid_exists(pids[0]) and psutil.Process(pids[0]).status() != psutil.STATUS_ZOMBIE)

    @unittest.skipIf(os.name == "nt", "process-group assertion is POSIX specific")
    def test_descendants_are_terminated_with_the_tree(self):
        """Uses the controlled runner directly with a harmless two-process Python program."""
        import sys
        from pathlib import Path
        from jarvisai.execution.process import build_child_env, run_controlled
        marker = self.tmp / "child.pid"
        parent = ("import subprocess,sys,time\n"
                  "c=subprocess.Popen([sys.executable,'-c','import time\\ntime.sleep(60)'])\n"
                  f"open({str(marker)!r},'w').write(str(c.pid))\ntime.sleep(60)\n")
        work = self.tmp / "tree"
        work.mkdir()
        out = run_controlled([sys.executable, "-c", parent], cwd=work, env=build_child_env(work), timeout_s=1.5,
                             output_limit=1000)
        self.assertTrue(out.timed_out)
        pid = int(marker.read_text())
        time.sleep(0.3)
        self.assertFalse(psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE)

    def test_workspace_cleanup_after_every_outcome(self):
        programs = [(L.PYTHON, "open('data.txt','w').write('x')\nprint(1)"), (L.PYTHON, "raise ValueError('x')"),
                    (L.JAVASCRIPT, "require('fs').writeFileSync('data.txt','x')"),
                    (L.JAVASCRIPT, "process.exit(2)"), (L.JAVASCRIPT, "while(true){}")]
        for lang, code in programs:
            self.need(lang)
            res = self.run_approved(code, lang, timeout_s=1)
            self.assertTrue(res.workspace_cleaned, (lang, code))
            self.assertEqual(self.leftovers(), [], (lang, code))

    def test_each_run_gets_its_own_workspace(self):
        self.need(L.JAVASCRIPT)
        code = "const fs=require('fs');console.log(fs.existsSync('left.txt'));fs.writeFileSync('left.txt','1')"
        first = self.run_approved(code, L.JAVASCRIPT)
        second = self.run_approved(code, L.JAVASCRIPT, message_id="msg-2")
        self.assertEqual((first.stdout.strip(), second.stdout.strip()), ("false", "false"))

    def test_python_restrictions_are_preserved(self):
        self.need(L.PYTHON)
        for code in ("import os", "import subprocess", "open('/etc/passwd')", "x = ().__class__",
                     "eval('1')", "class A: pass"):
            res = self.run_approved(code)
            self.assertFalse(res.success, code)
            self.assertIn(res.error.code, (ErrorCode.RESTRICTED_FEATURE, ErrorCode.RUNTIME_ERROR), code)
        res = self.run_approved("import os")
        self.assertEqual(res.error.code, ErrorCode.RESTRICTED_FEATURE)
        res = self.run_approved("import math\nprint(math.floor(2.5))\nopen('f.txt','w').write('1')")
        self.assertTrue(res.success, res.error)
        self.assertEqual(res.stdout.strip(), "2")

    def test_python_workspace_confinement(self):
        self.need(L.PYTHON)
        outside = self.tmp / "outside.txt"
        res = self.run_approved(f"open({str(outside)!r}, 'w').write('x')")
        self.assertFalse(res.success)
        self.assertFalse(outside.exists())
        res = self.run_approved("open('../escape.txt', 'w').write('x')")
        self.assertFalse(res.success)
        self.assertFalse((self.base / "escape.txt").exists())

    def test_results_are_retrievable_and_bounded(self):
        res = self.run_approved("print(1)")
        self.assertIs(self.engine.get_result(res.execution_id), res)
        self.assertIsNone(self.engine.get_result("nope"))
        for i in range(25):
            self.run_approved("print(1)", message_id=f"m{i}")
        self.assertIsNone(self.engine.get_result(res.execution_id))         # history is bounded (20)

    def test_node_permission_model_blocks_outside_reads_when_verified(self):
        self.need(L.JAVASCRIPT)
        info = self.engine.runtime_info(L.JAVASCRIPT)
        enforced = any("Permission Model verified" in line for line in info.limitations)
        secret = self.tmp / "secret.txt"
        secret.write_text("TOP-SECRET-VALUE", encoding="utf-8")
        res = self.run_approved(f"console.log(require('fs').readFileSync({str(secret)!r}, 'utf8'))", L.JAVASCRIPT)
        if enforced:
            self.assertFalse(res.success)
            self.assertNotIn("TOP-SECRET-VALUE", res.stdout)
        else:
            self.assertTrue(any("NOT restricted" in line for line in info.limitations))

    def test_network_is_never_reported_as_blocked_for_node(self):
        self.need(L.JAVASCRIPT)
        text = " ".join(self.engine.runtime_info(L.JAVASCRIPT).limitations)
        self.assertIn("Network: NOT restricted", text)
        self.assertIn("NOT an OS sandbox", text)


if __name__ == "__main__":
    unittest.main()
