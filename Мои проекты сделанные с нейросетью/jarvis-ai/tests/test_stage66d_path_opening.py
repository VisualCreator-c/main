"""Cross-platform contract tests for explicit file paths and remembered aliases.

Mocks never execute real scripts or touch the Windows desktop.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import default_nlu
from jarvisai.agent.planner import Planner
from jarvisai.core.executor import Executor
from jarvisai.core.types import PlanStep
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel, PathPolicy
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.tools.catalog import default_catalog
from jarvisai.understanding.pathcmd import absolute_windows_path, parse_path_command
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore

BASE = r"C:\Users\Пользователь\OneDrive\Рабочий стол\Music & Videos"
BAT = BASE + r"\service.bat"
TXT = BASE + r"\записки.txt"
MP3 = BASE + r"\Моя песня.mp3"


class PathUnderstandingTests(TestCase):
    def test_detects_full_paths_without_mutation_or_app_matching(self):
        for line, path, mode in ((f"запусти файл {BAT}", BAT, "run"),
                                 (f'открой файл "{TXT}"', TXT, "open"),
                                 (f"открой {MP3}", MP3, "open"),
                                 (f"открой файл по пути {TXT}", TXT, "open"),
                                 (f"run file {BAT}", BAT, "run")):
            with self.subTest(line=line):
                intent = default_nlu().parse(line)
                self.assertEqual(len(intent), 1)
                self.assertEqual(intent[0].name, "files.open_path")
                self.assertEqual(intent[0].slots, {"path": path, "mode": mode})

    def test_plan_has_one_path_tool_and_no_browser(self):
        registry = ToolRegistry()
        register_builtin(registry)
        intent = default_nlu().parse(f"запусти файл {BAT}")[0]
        plan = Planner(registry).plan(intent)
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool, "files.open_path")
        self.assertEqual(plan.steps[0].args, {"path": BAT, "mode": "run"})
        self.assertIsNotNone(default_catalog().get("files.open_path"))

    def test_absolute_path_validation(self):
        for invalid in ("relative/file.txt", r"C:relative\file.txt", r".\test.bat",
                        r"\\.\PhysicalDrive0", r"\\?\C:\test.txt", "C:\\X\\bad\nname.txt"):
            self.assertFalse(absolute_windows_path(invalid), invalid)
        self.assertTrue(absolute_windows_path(TXT))
        self.assertEqual(parse_path_command("открой Chrome"), None)
        self.assertEqual(parse_path_command("запусти файл ../evil.bat"), None)

    def test_existing_app_and_editor_commands_unchanged(self):
        nlu = default_nlu()
        self.assertEqual(nlu.parse("открой VS Code")[0].name, "app.open")
        self.assertEqual(nlu.parse("открой заметки в вижуал студио код")[0].name, "files.open_with")
        self.assertNotEqual(nlu.parse("открой youtube в chrome")[0].name, "files.open_path")


class PathExecutionTests(TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.folder = Path(td.name)
        self.policy = PathPolicy(protected=[], user_roots=[self.folder])
        self.reg = ToolRegistry()
        register_builtin(self.reg, policy=self.policy, home=self.folder, working_directory=self.folder)

    def _simulate_windows(self, file_name, answer, mode="run"):
        local = self.folder / file_name
        local.write_text("harmless fixture", encoding="utf-8")
        approvals = []
        opened = []

        def approval(req):
            approvals.append(req.risk.name)
            return answer

        with (mock.patch("jarvisai.tools.builtin.sys.platform", "win32"),
              mock.patch("jarvisai.tools.builtin.Path", side_effect=lambda _p: local),
              mock.patch("jarvisai.tools.builtin.winproc.desktop_allowed", return_value=True),
              mock.patch("jarvisai.tools.builtin.os.startfile", create=True, side_effect=lambda p: opened.append(("start", p))),
              mock.patch("jarvisai.tools.builtin.winproc.default_popen", return_value=lambda argv, **kwargs: opened.append(("edit", argv)))):
            executor = Executor(self.reg, approval)
            result = executor.run_step(PlanStep("files.open_path", {"path": BAT if mode == "run" else TXT, "mode": mode}))
        return result, approvals, opened

    def test_batch_never_starts_without_ui_confirmation(self):
        for answer in (None, Channel.VOICE):
            with self.subTest(answer=answer):
                result, approvals, opened = self._simulate_windows("example.bat", answer)
                self.assertFalse(result.ok)
                self.assertEqual(approvals, ["STRICT"])
                self.assertEqual(opened, [])

    def test_batch_starts_once_after_ui_confirmation(self):
        result, approvals, opened = self._simulate_windows("example.bat", Channel.UI)
        self.assertTrue(result.ok, result)
        self.assertEqual(approvals, ["STRICT"])
        self.assertEqual(len(opened), 1)
        self.assertEqual(opened[0][0], "start")
        self.assertEqual(result.data["requested"], True)

    def test_open_document_does_not_need_confirmation(self):
        result, approvals, opened = self._simulate_windows("text.txt", None, "open")
        self.assertTrue(result.ok, result)
        self.assertEqual(approvals, [])
        self.assertEqual(opened[0][0], "start")

    def test_open_batch_is_view_only(self):
        result, approvals, opened = self._simulate_windows("example.bat", None, "open")
        self.assertTrue(result.ok, result)
        self.assertEqual(approvals, [])
        self.assertEqual(opened[0][0], "edit")
        self.assertEqual(opened[0][1][0], "notepad.exe")

    def test_non_windows_reports_not_supported(self):
        result = self.reg.get("files.open_path").handler(path=TXT, mode="open")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_supported")

    def test_bad_path_and_mode_fail_closed(self):
        tool = self.reg.get("files.open_path")
        for path, mode in (("relative.txt", "open"), (TXT, "unknown")):
            self.assertFalse(tool.handler(path=path, mode=mode).ok)


class MemoryAliasPathTests(TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.store = WorkflowStore(Path(td.name) / "data.db")
        self.addCleanup(self.store.close)
        reg = ToolRegistry()
        register_builtin(reg, policy=PathPolicy(protected=[]))
        self.core = JarvisCore(reg, lambda _req: Channel.UI)
        self.plan = Tier.PRO
        self.workflow = WorkflowService(self.store, lambda: self.plan, self.core)
        self.core.workflows = self.workflow
        self.workflow.remember("запретка", "app", f"запусти файл {BAT}")

    def test_remembered_alias_expands_without_duplicate_verb(self):
        self.assertEqual(self.workflow.expand("запусти запретка"), f"запусти файл {BAT}")
        self.assertEqual(self.workflow.expand("запусти {{запретка}}"), f"запусти файл {BAT}")
        self.assertEqual(self.workflow.expand("{{запретка}}"), f"запусти файл {BAT}")

    def test_short_macro_uses_saved_long_path_and_same_strict_tool(self):
        for command in ("запусти запретка", "{{запретка}}", "запусти {{запретка}}"):
            with self.subTest(command=command):
                program = self.workflow.program([command], "macro")
                self.assertEqual(len(program), 1)
                self.assertEqual(program[0].step.tool, "files.open_path")
                self.assertEqual(program[0].step.args["path"], BAT)
                self.assertEqual(program[0].step.args["mode"], "run")

    def test_contextual_happ_route_does_not_intercept_explicit_file_path(self):
        self.plan = Tier.MAX
        program = self.workflow.program(["открой Happ", "запусти запретка"], "macro")
        self.assertEqual([item.step.tool for item in program], ["app.open", "files.open_path"])

    def test_direct_core_alias_reaches_file_tool_without_browser_search(self):
        reply = self.core.handle("запусти запретка")
        self.assertEqual([i.name for i in reply.intents], ["files.open_path"])
        self.assertFalse(reply.ok)          # Linux: must not execute, as designed
        self.assertEqual(reply.results[-1].error_code, "not_supported")

    def test_downgrade_hides_persistent_memory_and_disables_workflow(self):
        self.plan = Tier.FREE
        self.assertEqual(self.workflow.expand("запусти запретка"), "запусти запретка")
        with self.assertRaises(ValueError):
            self.workflow.expand("{{запретка}}")
