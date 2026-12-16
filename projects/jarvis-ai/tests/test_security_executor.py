import logging
import os
import tempfile
import unittest
from pathlib import Path

from jarvisai.core.executor import ConfirmationRequest, Executor
from jarvisai.core.types import Plan, PlanStep, Risk, ToolResult
from jarvisai.security.policy import Channel, Operation, PathPolicy, channel_accepted
from jarvisai.tools.registry import Param, ToolRegistry, ToolSpec


def make_registry(calls):
    reg = ToolRegistry()
    reg.register(ToolSpec("test.safe", "safe", (Param("x", int),), Risk.SAFE,
                          lambda x: (calls.append(("safe", x)), ToolResult.success("ok"))[1]))
    reg.register(ToolSpec("test.confirm", "c", (), Risk.CONFIRM,
                          lambda: (calls.append(("confirm",)), ToolResult.success())[1]))
    reg.register(ToolSpec("test.strict", "s", (), Risk.STRICT,
                          lambda: (calls.append(("strict",)), ToolResult.success())[1]))
    reg.register(ToolSpec("test.crash", "x", (), Risk.SAFE, lambda: 1 / 0))
    reg.register(ToolSpec("test.dyn", "d", (Param("n", str),), Risk.SAFE,
                          lambda n: ToolResult.success(),
                          risk_fn=lambda a: Risk.CONFIRM if a["n"] == "explorer" else Risk.SAFE))
    return reg


class ChannelTests(unittest.TestCase):
    def test_strict_rejects_voice(self):
        self.assertFalse(channel_accepted(Risk.STRICT, Channel.VOICE))
        self.assertTrue(channel_accepted(Risk.STRICT, Channel.UI))
        self.assertTrue(channel_accepted(Risk.CONFIRM, Channel.VOICE))


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)  # тест крэша инструмента намеренно шумит
        self.addCleanup(logging.disable, logging.NOTSET)
        self.calls = []
        self.logged = []
        self.answer = None
        self.asked = []

        def confirmer(req: ConfirmationRequest):
            self.asked.append(req.tool)
            return self.answer

        self.ex = Executor(make_registry(self.calls), confirmer,
                           lambda step, risk, res: self.logged.append((step.tool, risk, res.ok)))

    def test_safe_runs_without_confirmation(self):
        r = self.ex.run_step(PlanStep("test.safe", {"x": 1}))
        self.assertTrue(r.ok)
        self.assertEqual(self.asked, [])
        self.assertEqual(self.logged, [("test.safe", Risk.SAFE, True)])

    def test_confirm_denied_does_not_run(self):
        self.answer = None
        r = self.ex.run_step(PlanStep("test.confirm"))
        self.assertEqual(r.error_code, "cancelled")
        self.assertEqual(self.calls, [])

    def test_confirm_by_voice_ok(self):
        self.answer = Channel.VOICE
        self.assertTrue(self.ex.run_step(PlanStep("test.confirm")).ok)

    def test_strict_by_voice_rejected(self):
        self.answer = Channel.VOICE
        r = self.ex.run_step(PlanStep("test.strict"))
        self.assertEqual(r.error_code, "cancelled")
        self.assertEqual(self.calls, [])

    def test_strict_by_ui_ok(self):
        self.answer = Channel.UI
        self.assertTrue(self.ex.run_step(PlanStep("test.strict")).ok)

    def test_dynamic_risk_raises_only(self):
        self.answer = None
        self.assertTrue(self.ex.run_step(PlanStep("test.dyn", {"n": "notepad"})).ok)
        r = self.ex.run_step(PlanStep("test.dyn", {"n": "explorer"}))
        self.assertEqual(r.error_code, "cancelled")

    def test_invalid_args_and_unknown_tool(self):
        self.assertEqual(self.ex.run_step(PlanStep("test.safe", {"x": "a"})).error_code, "invalid_args")
        self.assertEqual(self.ex.run_step(PlanStep("test.safe", {})).error_code, "invalid_args")
        self.assertEqual(self.ex.run_step(PlanStep("test.safe", {"x": 1, "evil": 2})).error_code, "invalid_args")
        self.assertEqual(self.ex.run_step(PlanStep("nope")).error_code, "unknown_tool")
        self.assertEqual(self.calls, [])

    def test_bool_is_not_int(self):
        self.assertEqual(self.ex.run_step(PlanStep("test.safe", {"x": True})).error_code, "invalid_args")

    def test_tool_crash_is_contained(self):
        r = self.ex.run_step(PlanStep("test.crash"))
        self.assertEqual(r.error_code, "tool_error")

    def test_plan_stops_on_first_failure(self):
        plan = Plan((PlanStep("test.safe", {"x": 1}), PlanStep("test.crash"), PlanStep("test.safe", {"x": 2})))
        results = self.ex.run_plan(plan)
        self.assertEqual(len(results), 2)
        self.assertEqual(self.calls, [("safe", 1)])


class PathPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "home").mkdir()
        (self.tmp / "sys").mkdir()
        (self.tmp / "other").mkdir()
        self.pol = PathPolicy(protected=[self.tmp / "sys"], user_roots=[self.tmp / "home"])

    def test_user_create_is_safe(self):
        v = self.pol.classify(self.tmp / "home" / "Desktop" / "new", Operation.CREATE)
        self.assertTrue(v.allowed)
        self.assertEqual(v.risk, Risk.SAFE)

    def test_delete_needs_confirmation(self):
        v = self.pol.classify(self.tmp / "home" / "a.txt", Operation.DELETE)
        self.assertTrue(v.allowed)
        self.assertEqual(v.risk, Risk.CONFIRM)

    def test_protected_write_denied_read_ok(self):
        self.assertFalse(self.pol.classify(self.tmp / "sys" / "x.dll", Operation.DELETE).allowed)
        self.assertFalse(self.pol.classify(self.tmp / "sys", Operation.CREATE).allowed)
        self.assertTrue(self.pol.classify(self.tmp / "sys" / "x.dll", Operation.READ).allowed)

    def test_traversal_cannot_escape_into_protected(self):
        sneaky = self.tmp / "home" / ".." / "sys" / "x.dll"
        self.assertFalse(self.pol.classify(sneaky, Operation.MODIFY).allowed)

    def test_prefix_lookalike_is_not_protected(self):
        (self.tmp / "sys2").mkdir()
        self.assertTrue(self.pol.classify(self.tmp / "sys2" / "f", Operation.MODIFY).allowed)

    @unittest.skipIf(os.name == "nt", "symlink privileges differ on Windows")
    def test_symlink_into_protected_is_resolved(self):
        link = self.tmp / "home" / "link"
        link.symlink_to(self.tmp / "sys")
        self.assertFalse(self.pol.classify(link / "x.dll", Operation.DELETE).allowed)

    def test_outside_home_create_needs_confirmation(self):
        self.assertEqual(self.pol.classify(self.tmp / "other" / "n", Operation.CREATE).risk, Risk.CONFIRM)


if __name__ == "__main__":
    unittest.main()
