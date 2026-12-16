"""Macro, scenario and non-whitespace character quotas."""
import unittest

from jarvisai.licensing.tiers import Tier
from jarvisai.workflows.limits import (
    max_workflow_lines, max_workflow_chars, counted_chars, validate_workflow_lines,
)


class ProLineQuotaRc8Tests(unittest.TestCase):
    def test_exact_tier_quotas(self):
        for tier, macro, scenario, chars in (
            (Tier.FREE, 0, 0, 0),
            (Tier.PRO, 70, 70, 200),
            (Tier.MAX, 70, 70, 250),
        ):
            with self.subTest(tier=tier):
                self.assertEqual(max_workflow_lines(tier, "macro"), macro)
                self.assertEqual(max_workflow_lines(tier, "scenario"), scenario)
                self.assertEqual(max_workflow_chars(tier), chars)

    def test_pro_limits_apply_at_exact_boundary(self):
        for kind, cap in (("macro", 70), ("scenario", 70)):
            with self.subTest(kind=kind):
                commands = ["открой блокнот"] * cap
                validate_workflow_lines(commands, Tier.PRO, kind)
                with self.assertRaisesRegex(ValueError, f"{cap} строк"):
                    validate_workflow_lines(commands + ["открой блокнот"], Tier.PRO, kind)

    def test_max_inherits_pro_line_allowance(self):
        for kind, cap in (("macro", 70), ("scenario", 70)):
            validate_workflow_lines(["открой блокнот"] * cap, Tier.MAX, kind)
            with self.assertRaises(ValueError):
                validate_workflow_lines(["открой блокнот"] * (cap + 1), Tier.MAX, kind)

    def test_character_quota_excludes_whitespace(self):
        for tier, cap in ((Tier.PRO, 200), (Tier.MAX, 250)):
            with self.subTest(tier=tier):
                text = ("а 	" * cap)
                self.assertEqual(counted_chars(text), cap)
                validate_workflow_lines([text], tier)
                with self.assertRaisesRegex(ValueError, f"{cap} символов"):
                    validate_workflow_lines([text + "а"], tier)

    def test_free_cannot_access_macros_or_scenarios(self):
        for kind in ("macro", "scenario"):
            with self.assertRaises(PermissionError):
                validate_workflow_lines(["открой блокнот"], Tier.FREE, kind)


if __name__ == "__main__":
    unittest.main()
