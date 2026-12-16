"""Regression checks for the PRO 200 / MAX 250 non-space character limits."""
import unittest

from jarvisai.licensing.tiers import Tier
from jarvisai.workflows.limits import (
    counted_chars, max_workflow_chars, max_workflow_lines,
    validate_workflow_lines,
)


class UpdatedCharacterLimitTests(unittest.TestCase):
    def test_limits_and_updated_pro_row_quotas(self):
        self.assertEqual(max_workflow_chars(Tier.FREE), 0)
        self.assertEqual(max_workflow_chars(Tier.PRO), 200)
        self.assertEqual(max_workflow_chars(Tier.MAX), 250)
        for plan, macro, scenario in ((Tier.PRO, 70, 70), (Tier.MAX, 70, 70)):
            self.assertEqual(max_workflow_lines(plan, "macro"), macro)
            self.assertEqual(max_workflow_lines(plan, "scenario"), scenario)

    def test_exact_and_over_limit_for_both_kinds(self):
        for kind in ("macro", "scenario"):
            for plan, limit in ((Tier.PRO, 200), (Tier.MAX, 250)):
                with self.subTest(plan=plan, kind=kind):
                    command = "а" * limit
                    validate_workflow_lines([command], plan, kind)
                    validate_workflow_lines(["а " * limit], plan, kind)
                    self.assertEqual(counted_chars("а 	 " * limit), limit)
                    with self.assertRaisesRegex(ValueError, f"{limit} символов"):
                        validate_workflow_lines([command + "б"], plan, kind)

    def test_201_to_250_allowed_max_only(self):
        for n in (201, 220, 250):
            command = "р" * n
            validate_workflow_lines([command], Tier.MAX, "scenario")
            with self.assertRaisesRegex(ValueError, "200 символов"):
                validate_workflow_lines([command], Tier.PRO, "scenario")

    def test_no_free_bypass(self):
        with self.assertRaises(PermissionError):
            validate_workflow_lines(["test"], Tier.FREE)


if __name__ == "__main__":
    unittest.main()
