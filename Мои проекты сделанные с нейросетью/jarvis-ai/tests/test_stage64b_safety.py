import ctypes
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import psutil

from jarvisai.chat.code_recognition.models import CodeLanguage as L
from jarvisai.chat.local_models import MODEL_CATALOG
from jarvisai.execution import (CODE_EXEC_TOOL_ID, ErrorCode, ExecutionConfig, ExecutionEngine, ExecutionStatus)
from jarvisai.execution import process as proc
from jarvisai.execution.process import (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, JOB_OBJECT_LIMIT_PROCESS_MEMORY, JobError,
                                        WindowsJob, build_child_env, run_controlled)
from jarvisai.execution.workspace import (WorkspaceError, cleanup_run_dir, create_run_dir, validate_base,
                                          write_source)
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.manifest import Availability
from tests.exec_helpers import EngineCase, entitlements

PKG = Path(proc.__file__).parent


class ShellAndInstallTests(unittest.TestCase):
    def test_source_never_uses_a_shell_or_installs_packages(self):
        banned = [r"shell\s*=\s*True", r"os\.system", r"os\.popen", r"\bpip\s+install", r"\bnpm\s+(install|i)\b",
                  r"\bwinget\b", r"\bchoco\b", r"ensurepip", r"os\.startfile", r"ShellExecute"]
        for path in list(PKG.glob("*.py")) + [Path(sys.modules["jarvisai.chat.code_runner"].__file__)]:
            text = path.read_text(encoding="utf-8")
            for pattern in banned:
                self.assertIsNone(re.search(pattern, text), f"{path.name}: {pattern}")

    def test_popen_is_called_with_a_list_and_shell_false(self):
        seen = {}
        real = subprocess.Popen

        def spy(*args, **kwargs):
            seen["args"], seen["kwargs"] = args, kwargs
            return real(*args, **kwargs)
        # tempfile.gettempdir() honours Windows TEMP/TMP as well as POSIX TMPDIR.
        work = Path(tempfile.gettempdir()).resolve()
        out = run_controlled([sys.executable, "-c", "print(1)"], cwd=work, env=build_child_env(work), timeout_s=5,
                             output_limit=100, popen=spy)
        self.assertEqual(out.stdout.strip(), "1")
        self.assertIsInstance(seen["args"][0], list)
        self.assertIs(seen["kwargs"]["shell"], False)
        self.assertEqual(seen["kwargs"]["stdin"], subprocess.DEVNULL)

    def test_string_command_is_refused(self):
        with self.assertRaises(TypeError):
            run_controlled("echo hi", cwd=Path("."), env={}, timeout_s=1, output_limit=10)       # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            run_controlled([], cwd=Path("."), env={}, timeout_s=1, output_limit=10)

    def test_metacharacters_in_code_are_data_not_commands(self):
        work = Path(os.path.realpath("/tmp")) if os.name != "nt" else Path(os.environ["TEMP"])
        evil = "print('a'); import os; os.system('echo pwned') #"
        out = run_controlled([sys.executable, "-c", "import sys; print(len(sys.argv[1]))", evil], cwd=work,
                             env=build_child_env(work), timeout_s=5, output_limit=100)
        self.assertEqual(out.stdout.strip(), str(len(evil)))


class EnvironmentTests(EngineCase):
    SECRETS = {"JARVIS_LICENSE_KEY": "LIC-SECRET-1", "ANTHROPIC_API_KEY": "API-SECRET-2", "GITHUB_TOKEN": "TOK-3",
               "DB_PASSWORD": "PW-4", "NODE_OPTIONS": "--require /tmp/evil.js", "PYTHONPATH": "/tmp/evil",
               "AWS_SECRET_ACCESS_KEY": "AWS-5", "USERNAME_COOKIE": "C-6"}

    def test_build_child_env_is_an_allow_list(self):
        host = dict(self.SECRETS, SYSTEMROOT="C:\\Windows", PATH="/x", HOME="/home/me", APPDATA="C:\\Users\\me")
        env = build_child_env(self.tmp, host_env=host, extra=dict(self.SECRETS, MY_FLAG="1"))
        for name, value in self.SECRETS.items():
            self.assertNotIn(name, env)
            self.assertNotIn(value, env.values())
        self.assertNotIn("PATH", env)
        self.assertEqual(env["HOME"], str(self.tmp))
        self.assertEqual(env["TEMP"], str(self.tmp / "tmp"))
        self.assertEqual(env["MY_FLAG"], "1")                     # harmless explicit extras survive
        self.assertNotEqual(env["APPDATA"], "C:\\Users\\me")
        self.assertEqual(env.get("SYSTEMROOT"), "C:\\Windows" if os.name == "nt" else None)

    def test_systemroot_is_copied_only_when_absolute(self):
        abs_root = "C:\\Windows" if os.name == "nt" else "/windows"
        self.assertEqual(build_child_env(self.tmp, host_env={"SYSTEMROOT": abs_root})["SYSTEMROOT"], abs_root)
        self.assertNotIn("SYSTEMROOT", build_child_env(self.tmp, host_env={"SYSTEMROOT": "rel\\win"}))

    def test_node_does_not_see_application_secrets(self):
        self.need(L.JAVASCRIPT)
        with mock.patch.dict(os.environ, self.SECRETS):
            res = self.run_approved("console.log(JSON.stringify(process.env))", L.JAVASCRIPT)
        self.assertTrue(res.success, res.error)
        for value in self.SECRETS.values():
            self.assertNotIn(value, res.stdout)
        names = set(__import__("json").loads(res.stdout))
        self.assertFalse(names & set(self.SECRETS), names)
        self.assertNotIn("PATH", names)

    def test_python_child_does_not_see_application_secrets(self):
        self.need(L.PYTHON)
        with mock.patch.dict(os.environ, self.SECRETS):
            res = self.run_approved("print('ok')")
        self.assertTrue(res.success)
        # The runner's env is a fixed two-variable dict; assert that against its source of truth.
        import inspect
        from jarvisai.chat import code_runner
        self.assertIn('env = {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}', inspect.getsource(code_runner))


class WorkspaceSafetyTests(EngineCase):
    def test_validate_base_rejects_dangerous_paths(self):
        for bad in ("relative/dir", str(self.tmp / ".." / "x"), "/" if os.name != "nt" else "C:\\", "",
                    str(self.tmp / "a,b"), str(self.tmp / "a*b"), str(Path.home())):
            with self.assertRaises(WorkspaceError, msg=bad):
                validate_base(bad)

    def test_validate_base_rejects_symlinked_base(self):
        target = self.tmp / "real"
        target.mkdir()
        link = self.tmp / "link"
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available")
        with self.assertRaises(WorkspaceError):
            validate_base(link)

    def test_protected_directories_are_refused(self):
        protected = self.tmp / "appdata" / "licensing"
        protected.mkdir(parents=True)
        for candidate in (protected, protected / "inner", self.tmp / "appdata", self.tmp):
            with self.assertRaises(WorkspaceError, msg=str(candidate)):
                validate_base(candidate, [protected])
        self.assertEqual(validate_base(self.tmp / "elsewhere", [protected]), (self.tmp / "elsewhere").resolve())

    def test_engine_rejects_traversal_workspace(self):
        for ws in (self.tmp / ".." / "escape", Path("relative")):
            res = self.run_approved("print(1)", workspace=ws)
            self.assertFalse(res.started)
            self.assertEqual(res.error.code, ErrorCode.INVALID_WORKSPACE, ws)

    def test_engine_rejects_workspace_over_protected_roots(self):
        guarded = ExecutionEngine(entitlements(), ExecutionConfig(self.base, forbidden_roots=(self.base,)))
        req = self.request("print(1)")
        res = guarded.execute(req, guarded.approvals.issue(req))
        self.assertEqual(res.error.code, ErrorCode.INVALID_WORKSPACE)

    def test_source_file_names_are_fixed_and_exclusive(self):
        base = validate_base(self.base)
        run = create_run_dir(base)
        for bad in ("../evil.js", "evil.js", "main.js/../../x", "C:\\x.js", ""):
            with self.assertRaises(WorkspaceError, msg=bad):
                write_source(run, bad, "x")
        write_source(run, "main.js", "first")
        with self.assertRaises(WorkspaceError):
            write_source(run, "main.js", "second")                # O_EXCL: never overwrites
        self.assertEqual((run / "main.js").read_text(encoding="utf-8"), "first")

    def test_source_file_never_follows_a_planted_link(self):
        base = validate_base(self.base)
        run = create_run_dir(base)
        victim = self.tmp / "victim.txt"
        victim.write_text("keep", encoding="utf-8")
        try:
            (run / "main.js").symlink_to(victim)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available")
        with self.assertRaises(WorkspaceError):
            write_source(run, "main.js", "overwritten")
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")

    def test_cleanup_refuses_foreign_directories(self):
        base = validate_base(self.base)
        important = base / "important"
        important.mkdir()
        (important / "f.txt").write_text("x", encoding="utf-8")
        self.assertFalse(cleanup_run_dir(important, base))
        self.assertTrue((important / "f.txt").exists())
        outside = self.tmp / "run-outside"
        outside.mkdir()
        self.assertFalse(cleanup_run_dir(outside, base))
        self.assertTrue(outside.exists())

    def test_run_directories_are_unique(self):
        base = validate_base(self.base)
        runs = {create_run_dir(base) for _ in range(20)}
        self.assertEqual(len(runs), 20)
        for run in runs:
            self.assertEqual(run.parent, base)
            self.assertTrue((run / "tmp").is_dir())

    @unittest.skipIf(os.name == "nt", "POSIX mode bits")
    def test_run_directories_are_owner_only(self):
        run = create_run_dir(validate_base(self.base))
        self.assertEqual(run.stat().st_mode & 0o077, 0)

    def test_python_code_cannot_reach_the_application_directories(self):
        self.need(L.PYTHON)
        chat = self.tmp / "chat_history.db"
        chat.write_text("history", encoding="utf-8")
        res = self.run_approved(f"print(open({str(chat)!r}).read())")
        self.assertFalse(res.success)
        self.assertNotIn("history", res.stdout)


class DuplicateAndConcurrencyTests(EngineCase):
    def _start_long(self, message_id="msg-1", lang=L.PYTHON):
        req = self.request("while True:\n    pass" if lang is L.PYTHON else "while(true){}", lang,
                           message_id=message_id, timeout_s=10)
        handle = self.engine.start(req, self.engine.approvals.issue(req))
        deadline = time.monotonic() + 5
        while not self.engine.is_running(handle.execution_id) and time.monotonic() < deadline:
            time.sleep(0.01)
        return req, handle

    def test_identical_request_cannot_run_twice_concurrently(self):
        req, first = self._start_long()
        second = self.engine.execute(req, self.engine.approvals.issue(req))
        self.assertFalse(second.started)
        self.assertEqual(second.error.code, ErrorCode.DUPLICATE)
        first.cancel()
        first.wait(8)
        self.assertEqual(first.result.status, ExecutionStatus.CANCELLED)

    def test_different_request_is_refused_while_one_runs(self):
        _, first = self._start_long("msg-1")
        other = self.request("print(2)", message_id="msg-2")
        res = self.engine.execute(other, self.engine.approvals.issue(other))
        self.assertEqual(res.error.code, ErrorCode.BUSY)
        first.cancel()
        first.wait(8)
        self.assertTrue(self.engine.execute(other, self.engine.approvals.issue(other)).success)

    def test_execution_id_cannot_be_replayed(self):
        prepared = self.engine.prepare(self.request("print(1)"))
        first = self.engine.execute(prepared, self.engine.approvals.issue(prepared.request))
        self.assertTrue(first.success)
        replay = self.engine.execute(prepared, self.engine.approvals.issue(prepared.request))
        self.assertEqual(replay.error.code, ErrorCode.DUPLICATE)

    def test_concurrent_attempts_with_one_approval_run_once(self):
        req = self.request("print('once')")
        approval = self.engine.approvals.issue(req)
        results, barrier = [], threading.Barrier(4)

        def attempt():
            barrier.wait()
            results.append(self.engine.execute(req, approval))
        threads = [threading.Thread(target=attempt) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        self.assertEqual(sum(1 for r in results if r.started), 1)
        self.assertEqual(sum(1 for r in results if r.success), 1)
        self.assertEqual(self.leftovers(), [])


class EntitlementTests(EngineCase):
    def test_uses_the_existing_code_exec_tool_and_plan(self):
        catalog = default_catalog()
        manifest = catalog.get(CODE_EXEC_TOOL_ID)
        self.assertEqual(CODE_EXEC_TOOL_ID, "code.run_python")
        self.assertEqual(manifest.min_plan, Tier.PRO)
        self.assertEqual([p.value for p in manifest.permissions], ["code.exec"])
        self.assertEqual(manifest.availability, Availability.PLANNED)       # 6.4B does not flip the catalog

    def test_free_plan_is_denied_even_with_a_valid_approval(self):
        engine = ExecutionEngine(entitlements(Tier.FREE), ExecutionConfig(self.base))
        req = self.request("print(1)")
        res = engine.execute(req, engine.approvals.issue(req))
        self.assertFalse(res.started)
        self.assertEqual(res.error.code, ErrorCode.ENTITLEMENT_DENIED)
        self.assertIn("PRO", res.error.message)
        self.assertEqual(self.leftovers(), [])
        prepared = engine.prepare(req)
        self.assertFalse(prepared.entitlement_ok)

    def test_pro_and_max_are_allowed(self):
        for plan in (Tier.PRO, Tier.MAX):
            engine = ExecutionEngine(entitlements(plan), ExecutionConfig(self.base))
            req = self.request("print(1)", message_id=f"m-{plan.value}")
            self.assertTrue(engine.execute(req, engine.approvals.issue(req)).success, plan)

    def test_javascript_uses_the_same_entitlement(self):
        self.need(L.JAVASCRIPT)
        engine = ExecutionEngine(entitlements(Tier.FREE), ExecutionConfig(self.base))
        req = self.request("console.log(1)", L.JAVASCRIPT)
        self.assertEqual(engine.execute(req, engine.approvals.issue(req)).error.code, ErrorCode.ENTITLEMENT_DENIED)

    def test_entitlement_is_rechecked_at_execution_time(self):
        plan = {"tier": Tier.PRO}
        from tests.exec_helpers import FixedPlan
        from jarvisai.entitlements.service import EntitlementService
        source = FixedPlan(Tier.PRO)
        engine = ExecutionEngine(EntitlementService(default_catalog(), source), ExecutionConfig(self.base))
        req = self.request("print(1)")
        approval = engine.approvals.issue(req)
        source.plan = Tier.FREE                                   # downgrade between approval and run
        res = engine.execute(req, approval)
        self.assertEqual(res.error.code, ErrorCode.ENTITLEMENT_DENIED)

    def test_failing_entitlement_check_fails_closed(self):
        broken = SimpleNamespace(check_tool=mock.Mock(side_effect=RuntimeError("boom")))
        engine = ExecutionEngine(broken, ExecutionConfig(self.base))
        req = self.request("print(1)")
        self.assertEqual(engine.execute(req, engine.approvals.issue(req)).error.code, ErrorCode.ENTITLEMENT_DENIED)
        denied = SimpleNamespace(check_tool=lambda _t: SimpleNamespace(allowed=False, message="no"))
        engine = ExecutionEngine(denied, ExecutionConfig(self.base))
        self.assertEqual(engine.execute(req, engine.approvals.issue(req)).error.code, ErrorCode.ENTITLEMENT_DENIED)

    def test_engine_cannot_be_built_without_an_entitlement_gate(self):
        with self.assertRaises(TypeError):
            ExecutionEngine(None, ExecutionConfig(self.base))      # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            ExecutionEngine(object(), ExecutionConfig(self.base))  # type: ignore[arg-type]

    def test_local_model_access_and_plan_matrix_are_unchanged(self):
        self.assertEqual([(m.model_id, m.min_plan) for m in MODEL_CATALOG],
                         [("jarvis-nano", Tier.FREE), ("jarvis-lite", Tier.FREE), ("jarvis-pro", Tier.FREE),
                          ("jarvis-ultra", Tier.FREE)])
        self.assertEqual(entitlements(Tier.FREE).check_tool(CODE_EXEC_TOOL_ID).code, "plan_required")
        self.assertEqual(entitlements(Tier.PRO).check_tool(CODE_EXEC_TOOL_ID).code, "ok")


class FakeKernel32:
    def __init__(self, fail: str = ""):
        self.calls, self.fail = [], fail

    def CreateJobObjectW(self, *a):
        self.calls.append(("create",))
        return 0 if self.fail == "create" else 77

    def SetInformationJobObject(self, handle, cls, ref, size):
        self.calls.append(("set", cls, ref._obj, size))
        return 0 if self.fail == f"set{cls}" else 1

    def AssignProcessToJobObject(self, job, proc_handle):
        self.calls.append(("assign", job, proc_handle))
        return 0 if self.fail == "assign" else 1

    def TerminateJobObject(self, job, code):
        self.calls.append(("terminate", job, code))
        return 1

    def CloseHandle(self, handle):
        self.calls.append(("close", handle))
        return 1


class WindowsJobObjectTests(unittest.TestCase):
    """Mocked kernel32 only. Real Windows behaviour is NOT verified by these tests."""

    def test_call_sequence_and_limits(self):
        k = FakeKernel32()
        job = WindowsJob(k, memory_limit=123456789, active_processes=5)
        job.create()
        job.assign(4242)
        job.terminate()
        job.close()
        names = [c[0] for c in k.calls]
        self.assertEqual(names, ["create", "set", "set", "assign", "terminate", "close"])
        extended = k.calls[1]
        self.assertEqual(extended[1], proc.JobObjectExtendedLimitInformation)
        flags = extended[2].BasicLimitInformation.LimitFlags
        self.assertTrue(flags & JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
        self.assertTrue(flags & JOB_OBJECT_LIMIT_PROCESS_MEMORY)
        self.assertEqual(extended[2].ProcessMemoryLimit, 123456789)
        self.assertEqual(extended[2].BasicLimitInformation.ActiveProcessLimit, 5)
        ui = k.calls[2]
        self.assertEqual(ui[1], proc.JobObjectBasicUIRestrictions)
        self.assertEqual(ui[2].UIRestrictionClass, proc.JOB_OBJECT_UILIMIT_ALL)
        self.assertEqual(k.calls[3][2], 4242)

    def test_creation_failures_raise(self):
        for stage in ("create", f"set{proc.JobObjectExtendedLimitInformation}", f"set{proc.JobObjectBasicUIRestrictions}"):
            with self.assertRaises(JobError, msg=stage):
                WindowsJob(FakeKernel32(stage)).create()
        job = WindowsJob(FakeKernel32("assign"))
        job.create()
        with self.assertRaises(JobError):
            job.assign(1)

    def test_failure_to_apply_the_job_fails_closed(self):
        """If the job cannot be applied the program is killed and reported, never left running."""
        work = Path(os.path.realpath("/tmp")) if os.name != "nt" else Path(os.environ["TEMP"])
        pids = []
        real = subprocess.Popen

        def popen(*a, **k):
            p = real(*a, **k)
            pids.append(p.pid)
            return p
        out = run_controlled([sys.executable, "-c", "import time; time.sleep(30)"], cwd=work,
                             env=build_child_env(work), timeout_s=20, output_limit=100, popen=popen,
                             use_job=True, job_factory=lambda: WindowsJob(FakeKernel32("assign")))
        self.assertIn("Job Object", out.isolation_error)
        self.assertLess(out.duration_s, 10)
        time.sleep(0.2)
        self.assertFalse(psutil.pid_exists(pids[0]) and psutil.Process(pids[0]).status() != psutil.STATUS_ZOMBIE)

    def test_job_is_terminated_and_closed_on_timeout(self):
        work = Path(os.path.realpath("/tmp")) if os.name != "nt" else Path(os.environ["TEMP"])
        k = FakeKernel32()
        out = run_controlled([sys.executable, "-c", "import time; time.sleep(30)"], cwd=work,
                             env=build_child_env(work), timeout_s=1, output_limit=100, use_job=True,
                             job_factory=lambda: WindowsJob(k))
        self.assertTrue(out.timed_out)
        names = [c[0] for c in k.calls]
        self.assertIn("terminate", names)
        self.assertEqual(names[-1], "close")

    def test_job_is_not_used_off_windows_by_default(self):
        if os.name == "nt":
            self.skipTest("Windows")
        factory = mock.Mock()
        work = Path("/tmp")
        run_controlled([sys.executable, "-c", "print(1)"], cwd=work, env=build_child_env(work), timeout_s=5,
                       output_limit=100, job_factory=factory)
        factory.assert_not_called()


class ProcessCleanupWithMocksTests(unittest.TestCase):
    def test_killer_is_invoked_on_timeout_and_cancel(self):
        work = Path("/tmp") if os.name != "nt" else Path(os.environ["TEMP"])
        killer = mock.Mock(wraps=proc.kill_process_tree)
        out = run_controlled([sys.executable, "-c", "import time; time.sleep(30)"], cwd=work,
                             env=build_child_env(work), timeout_s=1, output_limit=100, killer=killer)
        self.assertTrue(out.timed_out)
        killer.assert_called_once()
        event = threading.Event()
        killer = mock.Mock(wraps=proc.kill_process_tree)
        threading.Timer(0.5, event.set).start()
        out = run_controlled([sys.executable, "-c", "import time; time.sleep(30)"], cwd=work,
                             env=build_child_env(work), timeout_s=20, output_limit=100, cancel_event=event,
                             killer=killer)
        self.assertTrue(out.cancelled)
        killer.assert_called_once()
        self.assertLess(out.duration_s, 5)

    def test_already_cancelled_event_prevents_spawn(self):
        event = threading.Event()
        event.set()
        popen = mock.Mock()
        out = run_controlled([sys.executable, "-c", "print(1)"], cwd=Path("/tmp"), env={}, timeout_s=5,
                             output_limit=10, cancel_event=event, popen=popen)
        self.assertTrue(out.cancelled)
        popen.assert_not_called()

    def test_spawn_failure_is_reported_not_raised(self):
        out = run_controlled([sys.executable, "-c", "print(1)"], cwd=Path("/tmp"), env={}, timeout_s=5,
                             output_limit=10, popen=mock.Mock(side_effect=FileNotFoundError("gone")))
        self.assertIn("FileNotFoundError", out.spawn_error)
        self.assertIsNone(out.exit_code)

    def test_normal_exit_does_not_signal_process_groups(self):
        with mock.patch.object(os, "killpg", create=True) as killpg:
            run_controlled([sys.executable, "-c", "print(1)"], cwd=Path("/tmp") if os.name != "nt" else Path(os.environ["TEMP"]),
                           env={}, timeout_s=5, output_limit=10)
        killpg.assert_not_called()


if __name__ == "__main__":
    unittest.main()
