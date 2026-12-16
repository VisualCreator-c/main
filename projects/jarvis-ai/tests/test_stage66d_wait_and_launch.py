"""Universal launch confirmation and interruptible time delays in workflows.

Uses test doubles, not an installed application, an internet service, or Windows UI.
"""
from __future__ import annotations

import threading
import time
import unittest

from jarvisai.core.types import Risk, ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.registry import Param, ToolSpec
from tests.test_workflows import WorkflowTests


class WorkflowLaunchAndDelayTests(unittest.TestCase):
    setUp = WorkflowTests.setUp

    def execute(self, commands, kind="scenario"):
        workflow = self.service.save("", "Проверка", commands, kind=kind)
        return self.service.run(workflow)

    def test_launch_success_does_not_require_matching_window(self):
        self.registry._tools["window.list"] = ToolSpec(
            "window.list", "test", (Param("name", (str, type(None)), False, None),), Risk.SAFE,
            lambda name=None: self.fail("Implicit window polling is prohibited"))
        result = self.execute(["открой блокнот", "сколько времени"])
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.calls, ["notepad"])
        self.assertEqual([row["status"] for row in self.store.history()[0]["steps"]],
                         ["success", "success"])

    def test_launch_with_no_standard_window_is_still_successful(self):
        self.registry._tools.pop("window.list")
        self.assertTrue(self.execute(["открой блокнот"]).ok)
        self.assertEqual(self.calls, ["notepad"])

    def test_explicit_window_assertion_is_preserved(self):
        steps = self.service.compile(["жди окно блокнот"])
        self.assertEqual(steps[0].tool, "workflow.wait_window")
        self.assertEqual(steps[0].args["name"], "notepad")

    def test_decimal_seconds_parse_in_both_languages_and_separators(self):
        commands = ["подожди 5.3 сек.", "подожди 5,3 секунды", "wait 5.3 seconds"]
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(self.service.compile([command])[0].tool, "workflow.delay")
                self.assertEqual(self.service.compile([command])[0].args["seconds"], 5.3)

    def test_delay_supported_by_macros_and_scenarios(self):
        for kind in ("macro", "scenario"):
            with self.subTest(kind=kind):
                recorded = []
                actual = self.service._delay
                def observed(step, deadline):
                    recorded.append(step.args["seconds"])
                    return ToolResult.success("wait_complete")
                self.service._delay = observed
                try:
                    result = self.execute(["подожди 5.3 сек.", "открой блокнот"], kind)
                finally:
                    self.service._delay = actual
                self.assertTrue(result.ok, result.message)
                self.assertEqual(recorded, [5.3])
                self.assertEqual(self.calls[-1], "notepad")
                self.store.delete(self.store.workflows()[0]["id"])

    def test_real_short_pause_waits_and_finishes(self):
        start = time.monotonic()
        result = self.execute(["подожди 0.15 сек."])
        elapsed = time.monotonic() - start
        self.assertTrue(result.ok, result.message)
        self.assertGreaterEqual(elapsed, 0.13)
        self.assertLess(elapsed, 2)

    def test_cancel_during_delay_skips_next_action(self):
        entered = threading.Event()
        original = self.service._delay
        def observed(step, deadline):
            entered.set()
            return original(step, deadline)
        self.service._delay = observed
        workflow = self.service.save("", "Отмена", ["подожди 15 сек.", "открой блокнот"])
        outcome = []
        job = threading.Thread(target=lambda: outcome.append(self.service.run(workflow)), daemon=True)
        job.start()
        self.assertTrue(entered.wait(2))
        self.service.cancel()
        job.join(2)
        self.assertFalse(job.is_alive())
        self.assertFalse(outcome[0].ok)
        self.assertEqual(outcome[0].error_code, "cancelled")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.history()[0]["status"], "cancelled")

    def test_downgrade_during_delay_stops(self):
        entered = threading.Event()
        original = self.service._delay
        def observed(step, deadline):
            entered.set()
            return original(step, deadline)
        self.service._delay = observed
        workflow = self.service.save("", "Downgrade", ["подожди 15 сек.", "открой блокнот"])
        outcome = []
        job = threading.Thread(target=lambda: outcome.append(self.service.run(workflow)), daemon=True)
        job.start()
        self.assertTrue(entered.wait(2))
        self.plan = Tier.FREE
        job.join(2)
        self.assertFalse(job.is_alive())
        self.assertFalse(outcome[0].ok)
        self.assertEqual(outcome[0].error_code, "plan_required")
        self.assertEqual(self.calls, [])

    def test_invalid_delay_never_falls_back_to_app_launch(self):
        for command in ("подожди 0 сек.", "подожди 121 сек.", "подожди 5 минут",
                        "подожди -2 сек.", "подожди бесконечно"):
            with self.subTest(command=command):
                with self.assertRaisesRegex(ValueError, "ожидани"):
                    self.service.compile([command])
        self.assertEqual(self.calls, [])

    def test_respects_pro_max_limits_without_special_line_exemptions(self):
        self.assertEqual(self.service.max_lines(), 70)
        self.assertEqual(self.service.max_lines("scenario"), 70)
        self.assertEqual(self.service.max_chars(), 200)
        with self.assertRaisesRegex(ValueError, "строк"):
            self.service.compile(["подожди 1 сек."] * 71)
        self.plan = Tier.MAX
        self.assertEqual(self.service.max_lines(), 70)
        self.assertEqual(self.service.max_lines("scenario"), 70)
        self.assertEqual(self.service.max_chars(), 250)
        self.assertEqual(len(self.service.compile(["подожди 1 сек."] * 70)), 70)

    def test_ui_retries_not_found_only_after_successful_launch(self):
        attempted = []
        def click(element, window="", control_type=""):
            attempted.append(element)
            return ToolResult.failure("not_found", "control not present") if len(attempted) < 3 else ToolResult.success("clicked")
        self.registry._tools["ui.click"] = ToolSpec(
            "ui.click", "test", (Param("element", str), Param("window", str, False, ""),
                                    Param("control_type", str, False, "")), Risk.SAFE, click)
        result = self.execute(["открой блокнот", "нажми подключить"])
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(attempted), 3)
        self.assertEqual(self.calls, ["notepad"])

    def test_multistep_user_example_compiles_with_generic_tools(self):
        # The test inputs are illustrative; no application-specific routing
        # or hardcoded application names are added by this patch.
        self.plan = Tier.MAX
        commands = ["запусти клаудфлэр", "подожди 5.3 сек.", "нажми подключить",
                    "открой YouTube в Яндексе", "найди там песня 67",
                    "запусти первое видео"]
        program = self.service.program(commands, "macro")
        self.assertEqual([entry.step.tool for entry in program], [
            "app.open", "workflow.delay", "ui.click", "browser.open_url",
            "browser.navigate_url", "workflow.play_first_result"])
        self.assertEqual(program[1].step.args["seconds"], 5.3)

    def test_ui_never_retries_unconfirmed_action(self):
        attempted = []
        def click(element, window="", control_type=""):
            attempted.append(element)
            return ToolResult.failure("ui_unconfirmed", "could have clicked")
        self.registry._tools["ui.click"] = ToolSpec(
            "ui.click", "test", (Param("element", str), Param("window", str, False, ""),
                                    Param("control_type", str, False, "")), Risk.SAFE, click)
        result = self.execute(["открой блокнот", "нажми подключить"])
        self.assertFalse(result.ok)
        self.assertEqual(len(attempted), 1)

    def test_ui_risky_action_not_repeated(self):
        attempted = []
        def click(element, window="", control_type=""):
            attempted.append(element)
            return ToolResult.failure("not_found", "control not found")
        self.registry._tools["ui.click"] = ToolSpec(
            "ui.click", "test", (Param("element", str), Param("window", str, False, ""),
                                    Param("control_type", str, False, "")), Risk.CONFIRM, click)
        result = self.execute(["открой блокнот", "нажми подключить"])
        self.assertFalse(result.ok)
        self.assertEqual(len(attempted), 1)


if __name__ == "__main__":
    unittest.main()
