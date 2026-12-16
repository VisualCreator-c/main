"""No Qt needed: test the actual condition generator used by the GUI."""
import unittest

from jarvisai.workflows.condition_templates import ConditionTemplateError, make_condition_template


class ConditionTemplateTests(unittest.TestCase):
    def template(self, existing, max_lines=20, max_chars=35, condition="если Chrome открыт:"):
        return make_condition_template(existing, max_lines, max_chars,
                                       condition, "иначе:", "конец")

    def test_sixteen_existing_commands_accept_condition_with_four_remaining(self):
        existing = "\n".join(["открой блокнот"] * 16)
        additional = self.template(existing)
        lines = (existing + "\n" + additional).split("\n")
        self.assertEqual(len(lines), 19)
        self.assertEqual(lines[:16], ["открой блокнот"] * 16)
        self.assertEqual(lines[16], "если Chrome открыт:")
        self.assertEqual(lines[17], "    ")
        self.assertEqual(lines[18], "конец")

    def test_five_lines_available_can_include_else(self):
        existing = "\n".join(["открой блокнот"] * 15)
        result = self.template(existing)
        self.assertEqual(len(result.splitlines()), 5)
        self.assertIn("иначе:", result)

    def test_three_lines_available_can_include_if_without_else(self):
        existing = "\n".join(["открой блокнот"] * 17)
        result = self.template(existing)
        self.assertEqual(len(result.splitlines()), 3)
        self.assertNotIn("иначе", result)

    def test_two_lines_available_get_accurate_error_not_false_full_limit(self):
        existing = "\n".join(["открой блокнот"] * 18)
        with self.assertRaises(ConditionTemplateError) as err:
            self.template(existing)
        self.assertEqual((err.exception.reason, err.exception.available), ("lines", 2))

    def test_nonspace_character_limit_still_applies(self):
        with self.assertRaises(ConditionTemplateError) as err:
            self.template("", condition="если " + "x" * 36 + " открыт:")
        self.assertEqual(err.exception.reason, "chars")

    def test_pro_has_five_scenario_source_lines(self):
        self.assertEqual(len(self.template("", max_lines=5, max_chars=20).splitlines()), 5)
        with self.assertRaises(ConditionTemplateError):
            self.template("\n".join(["открой блокнот"] * 3), max_lines=5, max_chars=20)


if __name__ == "__main__":
    unittest.main()
