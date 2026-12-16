from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.runner import CoreRunner
from jarvisai.core.types import Risk, ToolResult
from jarvisai.entitlements.service import EntitlementService
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel, PathPolicy
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.registry import ToolRegistry, ToolSpec
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore
from tests.license_helpers import Env


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.plan = Tier.PRO
        self.calls = []
        self.registry = ToolRegistry()
        register_builtin(self.registry, home=self.root, working_directory=self.root,
                         policy=PathPolicy(protected=[], user_roots=[self.root]),
                         app_launcher=lambda app: self.calls.append(app) or True,
                         opener=lambda url: self.calls.append("browser") or True)
        from jarvisai.tools.registry import Param
        self.registry._tools["window.list"] = ToolSpec("window.list", "test",
            (Param("name", (str, type(None)), False, None),), Risk.SAFE,
            lambda name=None: ToolResult.success("ready", windows=[{"title": name}]))
        self.core = JarvisCore(self.registry, lambda _: Channel.UI)
        self.store = WorkflowStore(self.root / "workflows.db")
        self.addCleanup(self.store.close)
        self.service = WorkflowService(self.store, lambda: self.plan, self.core)
        self.core.workflows = self.service

    def macro(self, commands=None, name="Рабочий режим"):
        return self.service.save("", name, commands or ["открой блокнот", "создай файл report.txt с текстом привет"])

    def test_clear_runs_retains_active_run_workflows_and_preferences(self):
        workflow_id = self.store.save("", "Example", ["open notepad"], True, "example")
        workflow = self.store.workflows()[0]
        self.store.remember("editor", "app", "notepad")
        completed = self.store.begin(workflow, ["open notepad"])
        self.store.finish(completed, "success")
        active = self.store.begin(workflow, ["open notepad"])
        self.store.clear_history()
        self.assertEqual([row["id"] for row in self.store.history()], [active])
        self.assertEqual(self.store.workflows()[0]["id"], workflow_id)
        self.assertEqual(self.store.preferences()[0]["value"], "notepad")
        self.assertEqual(self.store._db.execute("SELECT run_id FROM run_steps").fetchall()[0][0], active)
        self.store.finish(active, "success")
        self.store.clear_history()
        self.assertEqual(self.store.history(), [])

    def test_voice_execution_survives_restart_and_uses_real_files(self):
        self.plan = Tier.MAX  # Source command is 34 non-space characters.
        macro = self.macro()
        reply = self.core.handle("Джарвис, запусти рабочий режим")
        self.assertTrue(reply.ok, reply.text)
        self.assertEqual(self.calls, ["notepad"])
        self.assertEqual((self.root / "report.txt").read_text(encoding="utf-8"), "привет")
        self.assertEqual(self.store.history()[0]["completed"], 2)
        restored = WorkflowStore(self.root / "workflows.db")
        try:
            self.assertEqual(restored.workflows()[0]["id"], macro)
            self.assertEqual(restored.history()[0]["status"], "success")
        finally:
            restored.close()

    def test_all_steps_are_prevalidated_and_no_fallback_can_act(self):
        with self.assertRaises(ValueError):
            self.macro(["открой блокнот", "расскажи историю"])
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.workflows(), [])

    def test_failed_step_stops_remaining_actions(self):
        self.plan = Tier.MAX  # 33-character source command is over the PRO cap.
        (self.root / "report.txt").write_text("original", encoding="utf-8")
        self.macro(["создай файл report.txt с текстом новый", "открой блокнот"])
        reply = self.core.handle("запусти рабочий режим")
        self.assertFalse(reply.ok)
        self.assertEqual(self.calls, [])
        self.assertEqual((self.root / "report.txt").read_text(), "original")
        self.assertEqual([row["status"] for row in self.store.history()[0]["steps"]], ["failed", "skipped"])

    def test_crud_disabled_duplicates_and_order(self):
        macro = self.macro(["открой блокнот"])
        with self.assertRaises(ValueError):
            self.macro(["открой браузер"], name="рабочий режим")
        self.service.save(macro, "Рабочий режим", ["открой браузер", "открой блокнот"], False)
        self.assertFalse(self.core.handle("запусти рабочий режим").ok)
        self.service.save(macro, "Рабочий режим", ["открой браузер", "открой блокнот"], True)
        self.assertTrue(self.core.handle("запусти рабочий режим").ok)
        self.assertEqual(self.calls, ["browser", "notepad"])
        self.service.delete(macro)
        self.assertEqual(self.store.workflows(), [])

    def test_free_denies_execution_and_persistent_memory_without_deleting(self):
        macro = self.macro(["открой блокнот"])
        self.service.remember("любимый редактор", "app", "VS Code")
        self.plan = Tier.FREE
        self.assertFalse(self.service.run(macro).ok)
        with self.assertRaises(PermissionError):
            self.service.preferences()
        with self.assertRaises(PermissionError):
            self.service.remember("test", "text", "value")
        self.assertEqual(self.service.expand("открой любимый редактор"), "открой любимый редактор")
        self.assertEqual(self.calls, [])
        self.plan = Tier.MAX
        self.assertEqual(self.service.expand("открой любимый редактор"), "открой vscode")
        self.assertTrue(self.service.run(macro).ok)

    def test_inferred_preferences_shared_with_chat_survive_reload(self):
        statement = "Привет. Мне нравится фильм Гарри Поттер!"
        self.assertEqual(self.core.handle(statement).text, "Запомнил ваше предпочтение.")
        self.assertIn("Гарри Поттер", self.service.preference_exchange("Какой фильм мне нравится?").message)
        self.assertEqual(self.service.preference_notes("фильм"), ("Гарри Поттер",))
        self.assertFalse(self.calls)
        self.service.preference_exchange("Запомни, что я люблю игру Portal.")
        # A second service opens the same database the next app session would load.
        reopened = WorkflowStore(self.root / "workflows.db")
        try:
            next_session = WorkflowService(reopened, lambda: self.plan, self.core)
            self.assertIn("Portal", self.core.handle("Какая игра мне нравится?").text)
            self.assertIn("Portal", next_session.preference_exchange("Какая игра мне нравится?").message)
            reopened.set_memory_enabled(False)
            self.assertEqual(next_session.preference_notes(), ())
            reopened.set_memory_enabled(True)
            self.plan = Tier.FREE
            result = next_session.preference_exchange("Я люблю книгу Солярис.")
            self.assertIn("недоступна", result.message)
            self.assertEqual(len(reopened.preferences()), 2)
        finally:
            reopened.close()

    def test_explicit_preferences_roundtrip_disable_forget_and_use_in_workflows(self):
        self.assertTrue(self.core.handle("запомни любимый редактор это VS Code").ok)
        self.assertTrue(self.core.handle("открой любимый редактор").ok)
        self.assertEqual(self.calls, ["vscode"])
        self.service.remember("проект", "folder", str(self.root))
        self.assertEqual(self.service.expand("открой проект {{проект}}"), f"открой проект {self.root}")
        self.service.store.set_memory_enabled(False)
        self.assertEqual(self.service.expand("открой любимый редактор"), "открой любимый редактор")
        with self.assertRaises(ValueError):
            self.service.expand("открой {{любимый редактор}}")
        self.service.store.set_memory_enabled(True)
        self.assertTrue(self.core.handle("забудь любимый редактор").ok)
        self.assertNotIn("vscode", self.core.handle("покажи память").text)
        self.assertEqual(self.service.compile(["открой проект /tmp"])[0].tool, "workflow.open_project")



class WorkflowSafetyTests(unittest.TestCase):
    def make(self, confirmer=None):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        reg = ToolRegistry()
        calls = []
        reg.register(ToolSpec("system.time", "test", (), Risk.STRICT,
                              lambda: calls.append("action") or ToolResult.success("ok")))
        core = JarvisCore(reg, confirmer or (lambda _: Channel.UI))
        plan = [Tier.PRO]
        store = WorkflowStore(Path(tmp.name) / "w.db")
        self.addCleanup(store.close)
        service = WorkflowService(store, lambda: plan[0], core)
        core.workflows = service
        service.save("", "Тест", ["сколько времени", "сколько времени"])
        return core, service, store, calls, plan

    def test_no_or_voice_cannot_confirm_strict_action(self):
        for answer in (None, Channel.VOICE):
            core, service, store, calls, _ = self.make(lambda _: answer)
            self.assertFalse(core.handle("запусти сценарий Тест").ok)
            self.assertEqual(calls, [])
            self.assertEqual(store.history()[0]["status"], "cancelled")

    def test_cancel_during_confirmation(self):
        core, service, store, calls, _ = self.make()
        def confirm(_):
            service.cancel()
            return Channel.UI
        core._exec._confirm = confirm
        self.assertFalse(core.handle("запусти сценарий Тест").ok)
        self.assertEqual(calls, [])
        self.assertEqual(store.history()[0]["status"], "cancelled")

    def test_downgrade_during_confirmation_blocks_even_free_tools(self):
        core, service, store, calls, plan = self.make()
        def confirm(_):
            plan[0] = Tier.FREE
            return Channel.UI
        core._exec._confirm = confirm
        self.assertFalse(core.handle("запусти сценарий Тест").ok)
        self.assertEqual(calls, [])
        self.assertEqual(store.history()[0]["status"], "denied")

    def test_cancel_between_steps_and_duplicate_run_request(self):
        core, service, store, calls, _ = self.make()
        entered, release = threading.Event(), threading.Event()
        def confirm(_):
            entered.set()
            release.wait(2)
            return Channel.UI
        core._exec._confirm = confirm
        runner = CoreRunner(core, lambda fn: fn())
        self.addCleanup(runner.shutdown)
        replies = []
        runner.submit("запусти сценарий Тест", replies.append)
        self.assertTrue(entered.wait(2))
        runner.submit("запусти сценарий Тест", replies.append)
        self.assertFalse(replies[0].ok)
        service.cancel()
        release.set()
        runner.shutdown()
        self.assertEqual(calls, [])
        self.assertEqual(len(store.history()), 1)

    def test_crash_history_is_interrupted_and_not_resumed(self):
        _, service, store, calls, _ = self.make()
        run = store.begin(store.workflows()[0], ["one", "two"])
        store.step(run, 0, "running")
        reopened = WorkflowStore(Path(store._db.execute("PRAGMA database_list").fetchone()[2]))
        try:
            self.assertEqual(reopened.history()[0]["status"], "interrupted")
            self.assertEqual([s["status"] for s in reopened.history()[0]["steps"]], ["interrupted", "skipped"])
            self.assertEqual(calls, [])
        finally:
            reopened.close()

    def test_signed_license_revocation_blocks_macro(self):
        env = Env()
        self.addCleanup(env.close)
        core, service, store, calls, _ = self.make()
        ent = EntitlementService(default_catalog(), env.manager)
        service._plan = ent.plan
        self.assertFalse(core.handle("запусти сценарий Тест").ok)
        token = env.issuer.issue(license_id="workflow", plan=Tier.PRO,
                                 issued_at=env.clock.now, duration_days=30)
        self.assertTrue(env.manager.activate(token).ok)
        self.assertTrue(core.handle("запусти сценарий Тест").ok)
        env.manager.apply_revocation(env.issuer.revoke("workflow", env.clock.now))
        calls.clear()
        self.assertFalse(core.handle("запусти сценарий Тест").ok)
        self.assertEqual(calls, [])


class WorkflowVoiceEditingTests(unittest.TestCase):
    setUp = WorkflowTests.setUp
    macro = WorkflowTests.macro
    def test_create_edit_delete_by_voice(self):
        reply = self.core.handle("создай сценарий Начало: открой блокнот; сколько времени")
        self.assertTrue(reply.ok, reply.text)
        self.assertEqual(self.calls, [])
        self.assertTrue(self.core.handle("измени сценарий Начало: открой блокнот").ok)
        self.assertEqual(len(self.store.workflows()[0]["commands"]), 1)
        self.assertTrue(self.core.handle("запусти начало").ok)
        self.assertEqual(self.calls, ["notepad"])
        self.assertTrue(self.core.handle("удали сценарий начало").ok)
        self.assertEqual(self.store.workflows(), [])

    def test_waiting_for_readiness_can_be_cancelled(self):
        from jarvisai.tools.registry import Param
        entered = threading.Event()
        def window_list(name=None):
            entered.set()
            return ToolResult.success("empty", windows=[])
        self.registry._tools["window.list"] = ToolSpec("window.list", "test",
            (Param("name", (str, type(None)), False, None),), Risk.SAFE, window_list)
        # Window readiness is an explicit assertion, not an implicit requirement
        # for a successful app launch (tray apps might have no top-level window).
        self.macro(["открой блокнот", "жди окно блокнот", "создай файл never.txt"])
        replies = []
        runner = CoreRunner(self.core, lambda callback: callback())
        self.addCleanup(runner.shutdown)
        runner.submit("запусти рабочий режим", replies.append)
        self.assertTrue(entered.wait(2))
        self.service.cancel()
        runner.shutdown()
        self.assertFalse((self.root / "never.txt").exists())
        self.assertEqual(self.store.history()[0]["status"], "cancelled")


class ConditionalWorkflowTests(unittest.TestCase):
    def setUp(self):
        WorkflowTests.setUp(self)
        self.plan = Tier.MAX  # Scenarios with branches require more than three source lines.

    def test_selects_branch_at_runtime_and_legacy_macros_stay_linear(self):
        import os
        original_cwd = os.getcwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, original_cwd)
        folder = Path("project")
        commands = [
            f"если папка {folder} существует:",
            "  открой VS Code",
            "иначе:",
            "  открой блокнот",
            "конец",
            "открой Spotify",
        ]
        with self.assertRaisesRegex(ValueError, "условия"):
            self.service.save("", "Обычный макрос", commands)
        self.service.save("", "Подготовка", commands, kind="scenario")
        self.assertTrue(self.core.handle("запусти подготовка").ok)
        folder.mkdir()
        self.assertTrue(self.core.handle("запусти подготовка").ok)
        self.assertEqual(self.calls, ["notepad", "spotify", "vscode", "spotify"])
        self.assertEqual([step["status"] for step in self.store.history()[0]["steps"]],
                         ["success", "success", "skipped", "success"])

    def test_nested_checks_and_explicit_failure_stop_later_actions(self):
        commands = [
            "если папка . существует",
            "если VS Code запущен",
            "открой VS Code",
            "иначе",
            "сообщи об ошибке: VS Code не запущен",
            "конец",
            "конец",
            "открой Spotify",
        ]
        from jarvisai.tools.registry import Param
        self.registry._tools["workflow.check_app"] = ToolSpec(
            "workflow.check_app", "test", (Param("name", str),), Risk.SAFE,
            lambda name: ToolResult.success(exists=False),
        )
        self.service.save("", "Проверка", commands, kind="scenario")
        reply = self.core.handle("запусти проверка")
        self.assertFalse(reply.ok)
        self.assertIn("VS Code не запущен", reply.text)
        self.assertEqual(self.calls, [])
        steps = self.store.history()[0]["steps"]
        self.assertEqual([step["status"] for step in steps],
                         ["success", "success", "skipped", "failed", "skipped"])

    def test_old_database_migrates_editable_records_as_macros(self):
        import sqlite3
        old_path = self.root / "legacy.db"
        with sqlite3.connect(old_path) as db:
            db.execute("CREATE TABLE workflows (id TEXT PRIMARY KEY, name TEXT, voice_key TEXT UNIQUE, "
                       "commands TEXT, enabled INTEGER, updated REAL)")
            db.execute('INSERT INTO workflows VALUES (?,?,?,?,?,?)',
                       ("old", "Original", "original", '["открой блокнот"]', 1, 0))
        migrated = WorkflowStore(old_path)
        self.addCleanup(migrated.close)
        record = migrated.workflows()[0]
        self.assertEqual(record["kind"], "macro")
        service = WorkflowService(migrated, lambda: Tier.PRO, self.core)
        self.assertEqual(service.save("old", "Updated", ["открой Spotify"]), "old")
        self.assertEqual(migrated.workflows()[0]["commands"], ["открой Spotify"])
