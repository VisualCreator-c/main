"""Regression checks for saved automations launched from the UI and by voice."""
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.runner import CoreRunner
from jarvisai.core.types import ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.registry import ToolRegistry
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore


class SavedWorkflowLaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tier = Tier.MAX
        self.core = JarvisCore(ToolRegistry(), lambda _: Channel.UI)
        self.store = WorkflowStore(Path(self.tmp.name) / "workflows.db")
        self.addCleanup(self.store.close)
        self.service = WorkflowService(self.store, lambda: self.tier, self.core)
        self.core.workflows = self.service
        self.id = self.service.save("", "Геймерский режим", ["пропусти"] * 3, kind="scenario")
        self.runner = CoreRunner(self.core, lambda fn: fn())
        self.addCleanup(self.runner.shutdown)

    def invoke(self, workflow_id, start_line=1):
        finished = threading.Event()
        results = []
        def collect(reply):
            results.append(reply)
            finished.set()
        self.runner.submit_workflow(workflow_id, collect, start_line=start_line)
        self.assertTrue(finished.wait(5), "Core worker did not return")
        self.assertEqual(len(results), 1)
        return results[0]

    def test_ui_uses_stable_id_even_if_saved_name_search_key_is_outdated(self):
        with self.store._lock, self.store._db:
            self.store._db.execute("UPDATE workflows SET voice_key=? WHERE id=?",
                                   ("старое имя", self.id))
        reply = self.invoke(self.id)
        self.assertTrue(reply.ok, reply.text)
        self.assertIn("Геймерский режим", reply.text)
        self.assertEqual(self.store.history()[0]["status"], "success")

    def test_voice_lookup_uses_actual_saved_name_not_stale_voice_key(self):
        with self.store._lock, self.store._db:
            self.store._db.execute("UPDATE workflows SET voice_key=? WHERE id=?",
                                   ("старое имя", self.id))
        self.assertTrue(self.service.is_run_request("запусти геймерский режим"))
        self.assertTrue(self.core.handle("запусти сценарий Геймерский режим").ok)
        self.assertFalse(self.service.is_run_request("запусти старое имя"))

    def test_ui_can_start_at_selected_source_line(self):
        reply = self.invoke(self.id, start_line=2)
        self.assertTrue(reply.ok, reply.text)
        steps = self.store.history()[0]["steps"]
        self.assertEqual([r["status"] for r in steps], ["skipped", "success", "success"])

    def test_invalid_or_deleted_id_does_not_run_anything(self):
        self.assertFalse(self.invoke("not-an-id").ok)
        self.assertEqual(self.store.history(), [])
        self.service.delete(self.id)
        self.assertFalse(self.invoke(self.id).ok)
        self.assertEqual(self.store.history(), [])

    def test_protection_remains_enforced(self):
        self.tier = Tier.FREE
        reply = self.invoke(self.id)
        self.assertFalse(reply.ok)
        self.assertEqual(reply.results[0].error_code, "plan_required")
        self.assertFalse(self.service.active)
        self.assertEqual(self.store.history(), [])

    def test_wrong_voice_name_gives_useful_error_and_never_launches(self):
        reply = self.core.handle("запусти сценарий Чужой режим")
        self.assertFalse(reply.ok)
        self.assertIn("чужой режим", reply.text.lower())
        self.assertEqual(self.store.history(), [])

    def test_ui_dispatch_uses_id_not_natural_language_nlu(self):
        source = (Path(__file__).resolve().parents[1] /
                  "src/jarvisai/ui/pages/macros_page.py").read_text(encoding="utf-8")
        self.assertIn('self.runner.submit_workflow(row["id"], self._finished, start_line=start_line)', source)

if __name__ == '__main__':
    unittest.main()
