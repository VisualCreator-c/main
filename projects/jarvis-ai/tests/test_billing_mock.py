import json
import unittest

from jarvisai.billing.base import BillingError, BillingUnavailable, NullBillingProvider
from jarvisai.billing.mock import MockBillingProvider
from jarvisai.licensing.model import DAY, LicenseState as S
from jarvisai.licensing.tiers import Tier
from tests.license_helpers import Env


class MockBillingTests(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.bill = MockBillingProvider(self.env.issuer, self.env.clock, device_id="dev-1")

    def subscribe(self, plan=Tier.PRO):
        cs = self.bill.create_checkout_session(plan, "customer-1")
        return self.bill.simulate_payment(cs.session_id)

    def test_checkout_is_clearly_mock_with_no_real_url(self):
        cs = self.bill.create_checkout_session(Tier.PRO, "c")
        self.assertTrue(cs.is_mock)
        self.assertIsNone(cs.url)
        self.assertEqual(cs.status, "mock_pending")

    def test_free_plan_cannot_be_purchased(self):
        with self.assertRaises(BillingError):
            self.bill.create_checkout_session(Tier.FREE, "c")

    def test_payment_is_never_reported_as_verified(self):
        cs = self.bill.create_checkout_session(Tier.PRO, "c")
        self.bill.simulate_payment(cs.session_id)
        v = self.bill.verify_payment(cs.session_id)
        self.assertFalse(v.verified)
        self.assertTrue(v.is_mock)

    def test_full_lifecycle_through_license_manager(self):
        sid = self.subscribe(Tier.PRO)
        m = self.env.manager
        res = m.activate(self.bill.issue_license(sid))
        self.assertTrue(res.ok)
        self.assertEqual((m.plan(), m.status().state, m.status().is_test), (Tier.PRO, S.ACTIVE, True))
        # апгрейд
        self.bill.change_plan(sid, Tier.MAX)
        self.assertEqual(m.activate(self.bill.issue_license(sid)).kind, "upgraded")
        # продление через вебхук
        self.env.clock.advance(days=20)
        r = self.bill.handle_webhook(json.dumps({"type": "subscription.renewed", "subscription_id": sid}).encode(), None)
        self.assertTrue(r.handled)
        self.assertFalse(r.signature_verified)
        self.assertEqual(m.activate(self.bill.issue_license(sid)).kind, "renewed")
        # проваленный платёж
        self.bill.handle_webhook(json.dumps({"type": "payment.failed", "subscription_id": sid}).encode(), None)
        m.activate(self.bill.issue_license(sid))
        self.assertEqual(m.status().state, S.PAST_DUE)
        # отмена: доступ до конца периода
        self.bill.cancel_subscription(sid)
        self.assertEqual(self.bill.get_subscription(sid).status, "cancelled")
        m.activate(self.bill.issue_license(sid))
        self.assertEqual((m.status().state, m.plan()), (S.CANCELLED, Tier.MAX))
        self.env.clock.advance(days=40)
        self.assertEqual(m.plan(), Tier.FREE)

    def test_immediate_cancel_issues_no_license(self):
        sid = self.subscribe()
        self.bill.cancel_subscription(sid, at_period_end=False)
        with self.assertRaises(BillingError):
            self.bill.issue_license(sid)

    def test_cannot_change_plan_of_cancelled_subscription(self):
        sid = self.subscribe()
        self.bill.cancel_subscription(sid)
        with self.assertRaises(BillingError):
            self.bill.change_plan(sid, Tier.MAX)

    def test_bad_webhooks_are_not_handled(self):
        sid = self.subscribe()
        for body in (b"not json", b"{}", json.dumps({"type": "x", "subscription_id": "nope"}).encode(),
                     json.dumps({"type": "weird", "subscription_id": sid}).encode()):
            self.assertFalse(self.bill.handle_webhook(body, None).handled)

    def test_mock_license_is_not_trusted_by_a_production_only_keyring(self):
        from jarvisai.licensing.manager import LicenseManager
        from jarvisai.licensing.store import LicenseStore
        from jarvisai.licensing.tokens import KeyRing
        sid = self.subscribe()
        prod = LicenseManager(LicenseStore(self.env.dir / "prod"), KeyRing(), clock=self.env.clock)
        self.assertFalse(prod.activate(self.bill.issue_license(sid)).ok)
        self.assertEqual(prod.plan(), Tier.FREE)

    def test_null_provider_reports_unavailable(self):
        n = NullBillingProvider()
        for call in (lambda: n.create_checkout_session(Tier.PRO, "c"), lambda: n.get_subscription("x"),
                     lambda: n.issue_license("x"), lambda: n.handle_webhook(b"", None)):
            with self.assertRaises(BillingUnavailable):
                call()


if __name__ == "__main__":
    unittest.main()
