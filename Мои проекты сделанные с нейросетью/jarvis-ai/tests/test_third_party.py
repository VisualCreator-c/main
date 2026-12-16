import unittest

from jarvisai.licensing.third_party import LicenseClass, classify, may_ship


class ClassifyTests(unittest.TestCase):
    def test_permissive(self):
        for lic in ("Apache-2.0", "Apache License 2.0", "MIT", "MIT License", "BSD-3-Clause",
                    "CC0-1.0", "CC BY 4.0", "cc-by-4.0"):
            self.assertEqual(classify(lic).cls, LicenseClass.COMMERCIAL_OK, lic)

    def test_notice_required_except_cc0(self):
        self.assertTrue(classify("MIT").notice_required)
        self.assertTrue(classify("CC BY 4.0").notice_required)
        self.assertFalse(classify("CC0-1.0").notice_required)

    def test_non_commercial_and_no_derivatives_are_restricted(self):
        for lic in ("CC BY-NC-SA 4.0", "CC-BY-NC-4.0", "cc-by-nc-sa-4.0", "CC BY-ND 4.0",
                    "Non-Commercial", "research only"):
            self.assertEqual(classify(lic).cls, LicenseClass.RESTRICTED, lic)

    def test_copyleft_needs_review(self):
        for lic in ("GPL-3.0-or-later", "LGPL-3.0", "AGPL-3.0", "MPL-2.0", "CC BY-SA 4.0"):
            self.assertEqual(classify(lic).cls, LicenseClass.COPYLEFT, lic)

    def test_unknown(self):
        for lic in (None, "", "Unknown", "See URL", "other", "Llama 3 Community License"):
            self.assertEqual(classify(lic).cls, LicenseClass.UNKNOWN, str(lic))

    def test_unlicense_is_not_mistaken_for_restricted(self):
        self.assertEqual(classify("Unlicense").cls, LicenseClass.COMMERCIAL_OK)


class MayShipTests(unittest.TestCase):
    def test_permissive_but_unverified_is_blocked(self):
        ok, why = may_ship("Apache-2.0", verified_from_source=False)
        self.assertFalse(ok)
        self.assertIn("not verified", why)

    def test_verified_permissive_is_allowed(self):
        self.assertTrue(may_ship("Apache-2.0", True)[0])

    def test_verified_but_non_commercial_is_blocked(self):
        self.assertFalse(may_ship("CC BY-NC-SA 4.0", True)[0])

    def test_verified_unknown_is_blocked(self):
        self.assertFalse(may_ship("Unknown", True)[0])


if __name__ == "__main__":
    unittest.main()
