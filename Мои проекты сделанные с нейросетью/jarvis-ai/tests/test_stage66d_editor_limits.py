"""Macro line quotas independent of apps, browsers, workflow contents and GUI."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest

from jarvisai.licensing.tiers import Tier
from jarvisai.workflows.limits import (
    PRO_MAX_LINES, MAX_MAX_LINES, PRO_SCENARIO_MAX_LINES, MAX_SCENARIO_MAX_LINES,
    PRO_MAX_CHARS, MAX_MAX_CHARS,
    counted_chars, max_workflow_chars, max_workflow_lines, validate_workflow_lines,
)


class TierLineLimitTests(unittest.TestCase):
    def test_quotas_and_no_free_bypass(self):
        self.assertEqual((max_workflow_lines(Tier.PRO), max_workflow_chars(Tier.PRO)), (70, 200))
        self.assertEqual((max_workflow_lines(Tier.MAX), max_workflow_chars(Tier.MAX)), (70, 250))
        self.assertEqual(max_workflow_lines(Tier.PRO, "scenario"), 70)
        self.assertEqual(max_workflow_lines(Tier.MAX, "scenario"), 70)
        self.assertEqual((max_workflow_lines(Tier.FREE), max_workflow_chars(Tier.FREE)), (0, 0))
        with self.assertRaises(PermissionError):
            validate_workflow_lines(["открой блокнот"], Tier.FREE)

    def test_spaces_do_not_count_but_every_other_character_does(self):
        for tier, maximum in ((Tier.PRO, PRO_MAX_CHARS), (Tier.MAX, MAX_MAX_CHARS)):
            with self.subTest(tier=tier):
                line = "а" * 10 + "   \t\u00a0" + "б" * (maximum - 10)
                self.assertEqual(counted_chars(line), maximum)
                validate_workflow_lines([line], tier)
                with self.assertRaisesRegex(ValueError, f"{maximum} символов"):
                    validate_workflow_lines([line + "в"], tier)
                validate_workflow_lines(["   ".join("а" for _ in range(maximum))], tier)

    def test_new_character_limits_apply_to_macro_and_scenario_equally(self):
        for kind in ("macro", "scenario"):
            for tier, maximum in ((Tier.PRO, PRO_MAX_CHARS), (Tier.MAX, MAX_MAX_CHARS)):
                with self.subTest(kind=kind, tier=tier):
                    validate_workflow_lines(["Я" * maximum], tier, kind)
                    validate_workflow_lines([" Я\t" * maximum], tier, kind)
                    with self.assertRaisesRegex(ValueError, f"{maximum} символов"):
                        validate_workflow_lines(["Я" * (maximum + 1)], tier, kind)

    def test_201_to_250_characters_are_max_only_and_251_rejected(self):
        for n in (201, 215, 250):
            command = "в" * n
            validate_workflow_lines([command], Tier.MAX)
            with self.assertRaisesRegex(ValueError, "200 символов"):
                validate_workflow_lines([command], Tier.PRO)
        with self.assertRaisesRegex(ValueError, "250 символов"):
            validate_workflow_lines(["в" * 251], Tier.MAX)

    def test_line_counts_and_single_line_rule(self):
        for tier, kind, maximum in (
            (Tier.PRO, "macro", 70), (Tier.MAX, "macro", 70),
            (Tier.PRO, "scenario", 70), (Tier.MAX, "scenario", 70),
        ):
            with self.subTest(tier=tier, kind=kind):
                validate_workflow_lines(["открой блокнот"] * maximum, tier, kind)
                with self.assertRaisesRegex(ValueError, "строк"):
                    validate_workflow_lines(["открой блокнот"] * (maximum + 1), tier, kind)
                with self.assertRaisesRegex(ValueError, "непустую"):
                    validate_workflow_lines(["   "], tier, kind)
                with self.assertRaisesRegex(ValueError, "переноса"):
                    validate_workflow_lines(["открой\nблокнот"], tier, kind)
                with self.assertRaisesRegex(ValueError, "переноса"):
                    validate_workflow_lines(["открой\u2028блокнот"], tier, kind)

    def test_the_same_command_can_fit_max_and_be_rejected_on_pro(self):
        cmd = "а" * 201 + " " * 50
        validate_workflow_lines([cmd], Tier.MAX)
        with self.assertRaisesRegex(ValueError, "200 символов"):
            validate_workflow_lines([cmd], Tier.PRO)

    def test_existing_saved_overlimit_workflow_is_not_modified(self):
        from jarvisai.workflows.store import WorkflowStore
        from jarvisai.workflows.service import WorkflowService
        from jarvisai.agent.core import JarvisCore
        from jarvisai.tools.registry import ToolRegistry
        from jarvisai.security.policy import Channel
        with TemporaryDirectory() as folder:
            store = WorkflowStore(Path(folder) / "workflows.db")
            self.addCleanup(store.close)
            original = ["открой блокнот"] * 71
            ident = store.save("", "Старый", original, True, "старый")
            plan = [Tier.PRO]
            service = WorkflowService(store, lambda: plan[0], JarvisCore(ToolRegistry(), lambda _: Channel.UI))
            self.assertFalse(service.run(ident).ok)
            self.assertEqual(store.workflows()[0]["commands"], original)
            plan[0] = Tier.MAX
            # MAX has the same line allowance and preserves the stored data as well.
            self.assertEqual(service.max_lines(), 70)
            self.assertEqual(service.max_lines("scenario"), 70)
            self.assertEqual(service.max_chars(), 250)


try:
    from PySide6.QtWidgets import QApplication
    from jarvisai.ui.pages.workflow_editor import WorkflowEditor
except ImportError:
    QApplication = None
    WorkflowEditor = None


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class WorkflowEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_numbered_editor_ignores_spaces_and_uses_tier_limit(self):
        editor = WorkflowEditor()
        editor.set_limits(70, 200)
        editor.setPlainText("а" * PRO_MAX_CHARS + "    \nб")
        self.assertEqual(editor.blockCount(), 2)
        editor.insertPlainText("в")  # Appends in the current position; might be rejected.
        self.assertLessEqual(max(counted_chars(s) for s in editor.toPlainText().splitlines()), PRO_MAX_CHARS)
        editor.setPlainText("\n".join(["а"] * 69))
        editor.moveCursor(editor.textCursor().MoveOperation.End)
        editor.insertPlainText("\nсемидесятая")
        self.assertEqual(editor.blockCount(), 70)
        editor.insertPlainText("\nлишняя команда")
        self.assertEqual(editor.blockCount(), 70)

class WorkflowQuotaServiceTests(unittest.TestCase):
    def setUp(self):
        from tests.test_workflows import WorkflowTests
        WorkflowTests.setUp(self)

    def test_both_workflow_kinds_save_run_and_reject_extra_lines(self):
        for tier in (Tier.PRO, Tier.MAX):
            self.plan = tier
            for kind in ("macro", "scenario"):
                with self.subTest(kind=kind, tier=tier):
                    commands = ["сколько времени"] * 70
                    ident = self.service.save("", f"{tier.value} {kind}", commands, kind=kind)
                    result = self.service.run(ident)
                    self.assertTrue(result.ok, result.message)
                    self.assertEqual(self.store.history()[0]["completed"], 70)
                    with self.assertRaisesRegex(ValueError, "70 строк"):
                        self.service.save("", f"Лимит {kind}", commands + commands[:1], kind=kind)

    def test_existing_scenario_survives_character_quota_downgrade(self):
        self.plan = Tier.MAX
        original = ["создай файл big.txt с текстом " + "а" * 201]
        ident = self.service.save("", "Большой сценарий", original, kind="scenario")
        self.plan = Tier.PRO
        self.assertFalse(self.service.run(ident).ok)
        self.assertEqual(self.store.workflows()[0]["commands"], original)
        self.plan = Tier.MAX
        self.assertTrue(self.service.run(ident).ok)
