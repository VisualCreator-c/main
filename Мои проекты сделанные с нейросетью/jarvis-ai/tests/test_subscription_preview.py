"""Development license controls and graceful resource failure."""
import json
from unittest.mock import patch

from tests.test_subscription_ui import SubscriptionUiBase, real_qt_only
from tests.test_subscription import make_service
from jarvisai.licensing import tokens
from jarvisai.licensing.model import LicenseError
from jarvisai.licensing.tiers import Tier


class PreviewTests(SubscriptionUiBase):
    @real_qt_only
    def test_bundled_keys_activate_and_free_restores(self):
        keys = {tier.value: self.env.issuer.issue(license_id=tier.value, plan=tier,
                issued_at=int(self.env.clock()), duration_days=7) for tier in (Tier.PRO, Tier.MAX)}
        with patch("jarvisai.ui.pages.subscription_page.Path.read_text", return_value=json.dumps(keys)):
            page = self.page(make_service(self.env))
        for tier, button in page._preview_buttons:
            if tier is Tier.FREE:
                continue
            button.click()
            self.assertTrue(page._token.toPlainText().startswith("JARVIS1."))
            page._activate_btn.click()
            self.assertEqual(self.svc.snapshot().plan, tier)
        dict(page._preview_buttons)[Tier.FREE].click()
        self.assertEqual(self.svc.snapshot().plan, Tier.FREE)

    @real_qt_only
    def test_missing_keys_does_not_break_subscription_page(self):
        with patch("jarvisai.ui.pages.subscription_page.Path.read_text", side_effect=FileNotFoundError):
            page = self.page()
        self.assertEqual(page._preview_buttons, [])
        self.assertIn("docs/TEST_BUILD_LICENSING.md", page._preview_note.text())
        self.assertFalse(page._activate_btn.isHidden())

    @real_qt_only
    def test_invalid_json_shape_does_not_break_subscription_page(self):
        with patch("jarvisai.ui.pages.subscription_page.Path.read_text", return_value="[]"):
            page = self.page()
        self.assertEqual(page._preview_buttons, [])
        self.assertIn("docs/TEST_BUILD_LICENSING.md", page._preview_note.text())

    @real_qt_only
    def test_production_hides_controls(self):
        with patch("jarvisai.build_flags.BUILD_CHANNEL", "production"):
            page = self.page()
        self.assertEqual(page._preview_buttons, [])

    def test_production_rejects_bundled_keys(self):
        for tier in (Tier.PRO, Tier.MAX):
            token = self.env.issuer.issue(license_id=tier.value, plan=tier, issued_at=int(self.env.clock()), duration_days=7)
            self.assertTrue(tokens.parse_and_verify(token, self.env.keyring).key.is_test)
            with self.assertRaises(LicenseError):
                tokens.parse_and_verify(token, self.env.keyring.production_only())
