"""Generic macro diagnostics; no Happ, YouTube or real Windows dependencies."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import Risk, ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.registry import Param, ToolRegistry, ToolSpec
from jarvisai.workflows.diagnostics import failure_detail, failed_source_line, step_failure
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore


class GenericWorkflowDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.calls = []
        self.failure_on = None
        registry = ToolRegistry()

        def time_handler():
            self.calls.append(("time", None))
            if self.failure_on == len(self.calls):
                return ToolResult.failure("not_found", "Ресурс недоступен")
            return ToolResult.success("time")

        def app_handler(name, elevated=False):
            self.calls.append(("open", name))
            if self.failure_on == len(self.calls):
                return ToolResult.failure("ui_unconfirmed", "Окно не появилось")
            return ToolResult.success("opened")

        registry.register(ToolSpec("system.time", "time", (), Risk.SAFE, time_handler))
        registry.register(ToolSpec("app.open", "app", (Param("name", str), Param("elevated", bool, False, False)), Risk.SAFE, app_handler))
        self.registry = registry
        self.core = JarvisCore(registry, lambda _: Channel.UI)
        store = WorkflowStore(Path(temporary.name) / "workflows.db")
        self.addCleanup(store.close)
        self.plan = Tier.PRO
        self.service = WorkflowService(store, lambda: self.plan, self.core)
        self.core.workflows = self.service
        self.store = store

    def save_run(self, lines, kind="macro"):
        ident = self.service.save("", f"Пользовательский процесс {len(self.store.workflows()) + 1}", lines, kind=kind)
        return self.service.run(ident)

    def test_step_storage_error_still_finalizes_the_run_and_releases_runner(self):
        with patch.object(self.store, "step", side_effect=OSError("storage temporarily unavailable")):
            with self.assertLogs("jarvisai.workflows.service", level="ERROR"):
                result = self.save_run(["который час"])
        self.assertEqual(result.error_code, "workflow_error")
        self.assertEqual(self.store.history()[0]["status"], "failed")
        self.assertTrue(self.save_run(["который час"]).ok)

    def test_arbitrary_macro_length_from_one_to_supported_limit(self):
        for count in (1, 2, 3, 4, 8, 10):
            with self.subTest(count=count):
                self.plan = Tier.PRO if count <= 3 else Tier.MAX
                self.calls.clear()
                commands = (["сколько времени", "открой блокнот"] * 15)[:count]
                reply = self.save_run(commands)
                self.assertTrue(reply.ok, reply.message)
                self.assertEqual(len(self.calls), count)
                entry = self.store.history()[0]
                self.assertEqual((entry["completed"], entry["total"]), (count, count))

    def test_any_step_failure_has_number_command_code_and_generic_reason(self):
        self.plan = Tier.MAX
        self.failure_on = 3
        commands = ["сколько времени", "открой блокнот", "сколько времени", "открой блокнот"]
        reply = self.save_run(commands)
        self.assertFalse(reply.ok)
        self.assertEqual(reply.error_code, "not_found")
        self.assertEqual(reply.data["step_number"], 3)
        self.assertEqual(reply.data["total_steps"], 4)
        self.assertEqual(reply.data["status"], "NOT_FOUND")
        self.assertEqual(reply.data["tool"], "system.time")
        self.assertIn("Шаг 3 из 4", reply.message)
        self.assertIn("сколько времени", reply.message)
        self.assertIn("Объект или приложение не найдено", reply.message)
        self.assertEqual(len(self.calls), 3)
        history = self.store.history()[0]
        self.assertEqual([s["status"] for s in history["steps"]],
                         ["success", "success", "failed", "skipped"])
        self.assertIn("Объект или приложение не найдено", history["steps"][2]["detail"])
        self.assertEqual(history["detail"], reply.message)
        self.assertEqual(reply.data["run_id"], history["id"])

    def test_ui_failure_is_reported_with_same_format_regardless_of_app(self):
        self.failure_on = 1
        reply = self.save_run(["открой блокнот"])
        self.assertEqual(reply.error_code, "ui_unconfirmed")
        self.assertEqual(reply.data["status"], "UNCONFIRMED")
        self.assertIn("Шаг 1 из 1", reply.message)
        self.assertIn("Не удалось подтвердить результат действия", reply.message)
        self.assertIn("Окно не появилось", self.store.history()[0]["steps"][0]["detail"])

    def test_unrelated_commands_have_no_site_or_service_requirement(self):
        self.assertTrue(self.save_run(["сколько времени", "открой блокнот"]).ok)
        self.assertEqual(self.calls, [("time", None), ("open", "notepad")])

    def test_saved_workflow_compile_error_is_written_to_history(self):
        ident = self.service.save("", "Восстановление", ["сколько времени", "открой блокнот"])
        self.registry._tools.pop("app.open")  # Installed tool unavailable at run time.
        reply = self.service.run(ident)
        self.assertFalse(reply.ok)
        self.assertEqual(reply.error_code, "workflow_compile_error")
        self.assertEqual(reply.data["step_number"], 2)
        self.assertIn("Шаг 2 из 2", reply.message)
        self.assertIn("открой блокнот", reply.message)
        history = self.store.history()[0]
        self.assertEqual(history["status"], "failed")
        self.assertEqual([s["status"] for s in history["steps"]], ["skipped", "failed"])
        self.assertEqual(self.calls, [])

    def test_generic_categories_do_not_depend_on_software_names(self):
        self.assertEqual(failure_detail(ToolResult.failure("timeout")), "Истекло время ожидания")
        self.assertIn("Не удалось однозначно", failure_detail(ToolResult.failure("ambiguous", "Два варианта")))
        self.assertIn("недостаточно прав", failure_detail(ToolResult.failure("denied")))
        self.assertIn("не поддерживается", failure_detail(ToolResult.failure("not_supported")))
        self.assertIn("Не удалось подтвердить", failure_detail(ToolResult.failure("ui_unconfirmed")))
        self.assertEqual(failed_source_line(ValueError("Строка 8: неизвестная команда"), ["x"] * 8), 7)
        self.assertEqual(failed_source_line(ValueError("нет данных"), ["x", "y"]), 0)
        self.assertIn("Шаг 7 из 12", step_failure(7, 12, "команда", "ошибка"))


if __name__ == "__main__":
    unittest.main()
