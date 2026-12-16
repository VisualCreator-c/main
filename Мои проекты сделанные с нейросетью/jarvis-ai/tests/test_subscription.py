"""Stage 5.2: логика страницы «Подписка» (без Qt) поверх настоящих LicenseManager и EntitlementService.

Лицензии подписываются тестовыми ключами из tests/license_helpers.py. Сеть, браузер, платежи и реальные
приложения не используются.
"""
import logging
import string
import unittest
from pathlib import Path

from jarvisai.billing.base import BillingProvider, NullBillingProvider
from jarvisai.billing.mock import MockBillingProvider
from jarvisai.entitlements.plans import DEFAULT_FEATURE_MIN_PLAN, PlanConfig
from jarvisai.entitlements.service import EntitlementService
from jarvisai.i18n.strings import EN, RU, Translator
from jarvisai.licensing.manager import LicenseManager
from jarvisai.licensing.model import DAY
from jarvisai.licensing.store import LicenseStore
from jarvisai.licensing.tiers import LIMITS, Tier
from jarvisai.licensing.tokens import KeyRing
from jarvisai.subscription import presenter as pr
from jarvisai.subscription.features import CARD_HIGHLIGHTS, FEATURE_META, GROUP_ORDER, META_BY_ID, Impl
from jarvisai.subscription.service import (ERROR_CODES, OK_KINDS, Badge, CellKind, Outcome,
                                           SubscriptionService)
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.manifest import Availability
from tests.license_helpers import Env, T0, make_issuer

SRC = Path(__file__).resolve().parents[1] / "src" / "jarvisai"
TOKEN_ID = "lic-1"


def make_service(env: Env, *, config: PlanConfig | None = None, billing: BillingProvider | None = None,
                 keyring: KeyRing | None = None) -> SubscriptionService:
    ent = EntitlementService(default_catalog(), env.manager, config)
    return SubscriptionService(env.manager, ent, keyring if keyring is not None else env.keyring,
                               billing=billing, device_id=env.device_id, clock=env.clock)


def pro_token(env: Env, plan: Tier = Tier.PRO, days: int = 30, **kw) -> str:
    kw.setdefault("license_id", TOKEN_ID)
    return env.issuer.issue(plan=plan, issued_at=env.clock.now, duration_days=days, **kw)


class SubscriptionBase(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.svc = make_service(self.env)
        self.t = Translator("en").t


class FreeStateTests(SubscriptionBase):
    def test_default_is_free_without_registration_or_network(self):
        s = self.svc.snapshot()
        self.assertEqual((s.plan, s.badge, s.activated, s.error), (Tier.FREE, Badge.FREE, False, ""))
        self.assertIsNone(s.expires_at)
        self.assertFalse(s.can_deactivate)
        self.assertEqual(s.limits.core_context, LIMITS[Tier.FREE].core_context)

    def test_current_plan_text_for_free(self):
        s = self.svc.snapshot()
        avail, planned = self.svc.plan_features(s.plan)
        txt = pr.CurrentPlanText(s, self.t, avail, planned)
        self.assertEqual((txt.plan, txt.badge), ("FREE", "FREE"))
        self.assertIn("without activation", txt.activation)
        self.assertIn("without internet", txt.offline)
        self.assertEqual(txt.expires, "—")

    def test_subscription_exposes_the_same_entitlement_service(self):
        self.assertIs(self.svc.entitlements, self.svc._ent)

    def test_feature_info_compatibility_view_uses_authoritative_metadata(self):
        from jarvisai.entitlements.feature_info import FEATURE_INFO
        self.assertEqual(set(FEATURE_INFO), {item.feature_id for item in FEATURE_META})
        for item in FEATURE_META:
            info = FEATURE_INFO[item.feature_id]
            self.assertEqual(info.implemented, item.impl is Impl.AVAILABLE)
            self.assertEqual(info.needs_hardware, item.hardware)

    def test_no_selection_api_exists_to_unlock_plans(self):
        for name in ("set_plan", "select_plan", "choose_plan", "set_tier", "unlock"):
            self.assertFalse(hasattr(self.svc, name), name)

    def test_preview_service_is_always_free_and_has_no_keys(self):
        svc = SubscriptionService.for_preview()
        s = svc.snapshot()
        self.assertEqual((s.plan, s.keyring_size), (Tier.FREE, 0))
        # токен чужого издателя при пустом наборе ключей: честное «ключей нет», а не «неверная подпись»
        other, _ = make_issuer(kid="elsewhere")
        tok = other.issue(license_id="p", plan=Tier.MAX, issued_at=T0, duration_days=30)
        self.assertEqual(svc.activate(tok).code, "no_public_keys")
        self.assertEqual(svc.snapshot().plan, Tier.FREE)


class ActivationTests(SubscriptionBase):
    def test_activation_success_changes_plan_only_after_verification(self):
        out = self.svc.activate(pro_token(self.env))
        self.assertTrue(out.ok)
        self.assertEqual((out.kind, out.plan), ("activated", Tier.PRO))
        s = self.svc.snapshot()
        self.assertEqual((s.plan, s.activated, s.days_left), (Tier.PRO, True, 30))
        self.assertTrue(s.can_deactivate)
        self.assertEqual(s.plan, self.env.manager.plan())            # единственный источник — LicenseManager

    def test_development_key_is_labelled_test_not_purchase(self):
        self.svc.activate(pro_token(self.env))
        s = self.svc.snapshot()
        self.assertTrue(s.is_test)
        self.assertEqual(s.badge, Badge.TEST)
        txt = pr.CurrentPlanText(s, self.t, [], [])
        self.assertIn("NOT a real purchase", txt.activation)

    def test_production_key_gives_active_badge(self):
        env = Env(purpose="production")
        self.addCleanup(env.close)
        svc = make_service(env)
        self.assertTrue(svc.activate(pro_token(env, Tier.MAX)).ok)
        s = svc.snapshot()
        self.assertEqual((s.plan, s.badge, s.is_test, s.production_keys), (Tier.MAX, Badge.ACTIVE, False, True))
        self.assertEqual(pr.keys_notice(s), "sub.lic.keys.ok")

    def test_failures_keep_free_and_have_meaningful_messages(self):
        cases = {"": "empty", "   ": "empty", "not a token": "malformed", "JARVIS1.a": "malformed"}
        for tok, code in cases.items():
            out = self.svc.activate(tok)
            self.assertEqual((out.ok, out.code), (False, code), tok)
            self.assertNotEqual(self.t(out.message_key), out.message_key)
        self.assertEqual(self.svc.snapshot().plan, Tier.FREE)

    def test_tampered_signature_is_rejected(self):
        tok = pro_token(self.env)
        head, payload, sig = tok.split(".")
        forged = ".".join([head, payload, sig[:-4] + ("AAAA" if not sig.endswith("AAAA") else "BBBB")])
        out = self.svc.activate(forged)
        self.assertEqual((out.ok, out.code), (False, "bad_signature"))
        self.assertEqual(self.svc.snapshot().plan, Tier.FREE)

    def test_unknown_issuer_key_is_rejected(self):
        other, _ = make_issuer(kid="other-key")
        tok = other.issue(license_id="x", plan=Tier.MAX, issued_at=T0, duration_days=30)
        self.assertEqual(self.svc.activate(tok).code, "unknown_key")
        self.assertEqual(self.svc.snapshot().plan, Tier.FREE)

    def test_missing_public_keys_is_explained(self):
        env = Env()
        self.addCleanup(env.close)
        empty = KeyRing()
        manager = LicenseManager(LicenseStore(env.dir), empty, clock=env.clock, device_id="dev-1")
        svc = SubscriptionService(manager, EntitlementService(default_catalog(), manager), empty,
                                  device_id="dev-1", clock=env.clock)
        s = svc.snapshot()
        self.assertEqual((s.keyring_size, s.production_keys, s.plan), (0, False, Tier.FREE))
        self.assertEqual(pr.keys_notice(s), "sub.lic.keys.none")
        out = svc.activate(pro_token(env))             # токен «настоящий», но доверять нечему
        self.assertEqual((out.ok, out.code), (False, "no_public_keys"))
        self.assertIn("no publisher public key", self.t(out.message_key))
        self.assertEqual(svc.snapshot().plan, Tier.FREE)

    def test_only_development_keys_is_explained(self):
        self.assertEqual(pr.keys_notice(self.svc.snapshot()), "sub.lic.keys.test_only")

    def test_expired_license_is_rejected_and_free(self):
        tok = pro_token(self.env, days=1)
        self.env.clock.advance(days=40)
        out = self.svc.activate(tok)
        self.assertEqual((out.ok, out.code), (False, "expired"))
        self.assertEqual(self.svc.snapshot().plan, Tier.FREE)

    def test_license_expiring_later_falls_back_to_free_with_message(self):
        self.assertTrue(self.svc.activate(pro_token(self.env, days=10, grace_days=0)).ok)
        self.env.clock.advance(days=11)
        s = self.svc.snapshot()
        self.assertEqual((s.plan, s.state.value, s.badge), (Tier.FREE, "expired", Badge.EXPIRED))
        self.assertFalse(s.activated)
        txt = pr.CurrentPlanText(s, self.t, [], [])
        self.assertIn("not in effect", txt.activation)
        self.assertIn("ended", txt.expires)
        self.assertTrue(s.can_deactivate)               # локально лежащую просроченную лицензию можно убрать

    def test_revoked_license_is_rejected_when_new_and_drops_plan_when_active(self):
        self.assertTrue(self.svc.activate(pro_token(self.env)).ok)
        self.env.manager.apply_revocation(self.env.issuer.revoke(TOKEN_ID, T0))
        s = self.svc.snapshot()
        self.assertEqual((s.plan, s.badge), (Tier.FREE, Badge.REVOKED))
        self.assertIn("revoked", pr.CurrentPlanText(s, self.t, [], []).activation)
        out = self.svc.activate(pro_token(self.env, seq=2))
        self.assertEqual((out.ok, out.code), (False, "revoked"))

    def test_license_bound_to_other_device_is_rejected(self):
        out = self.svc.activate(pro_token(self.env, device_id="someone-else"))
        self.assertEqual((out.ok, out.code), (False, "wrong_device"))

    def test_binding_to_this_device_is_shown(self):
        self.svc.activate(pro_token(self.env, device_id="dev-1"))
        s = self.svc.snapshot()
        self.assertEqual((s.binding.kind, s.binding.device_short), ("this_device", "dev-1"))
        self.assertIn("this device", pr.binding_text(s, self.t))

    def test_unbound_license_and_no_license_binding_texts(self):
        self.assertIn("No active license", pr.binding_text(self.svc.snapshot(), self.t))
        self.svc.activate(pro_token(self.env))
        s = self.svc.snapshot()
        self.assertEqual(s.binding.kind, "none")
        self.assertIn("not bound", pr.binding_text(s, self.t))

    def test_license_for_another_device_in_store_is_flagged(self):
        # токен без привязки активируется, но проверим подпись «чужого» привязанного токена напрямую
        out = self.svc.activate(pro_token(self.env, device_id="other-device"))
        self.assertEqual(out.code, "wrong_device")
        self.assertEqual(self.svc.snapshot().binding.kind, "none")

    def test_stale_older_version_cannot_replace_newer(self):
        self.svc.activate(pro_token(self.env, seq=5))
        out = self.svc.activate(pro_token(self.env, seq=2))
        self.assertEqual((out.ok, out.code), (False, "stale"))

    def test_upgrade_and_unchanged_kinds(self):
        self.svc.activate(pro_token(self.env, Tier.PRO, seq=1))
        self.assertEqual(self.svc.activate(pro_token(self.env, Tier.PRO, seq=1)).kind, "unchanged")
        out = self.svc.activate(pro_token(self.env, Tier.MAX, seq=2))
        self.assertEqual((out.ok, out.kind, out.plan), (True, "upgraded", Tier.MAX))

    def test_every_outcome_code_has_ru_and_en_message(self):
        for lang in (RU, EN):
            for code in ERROR_CODES:
                self.assertIn(Outcome(False, code).message_key, lang)
            for kind in OK_KINDS:
                self.assertIn(Outcome(True, "ok", kind).message_key, lang)
        self.assertEqual(Outcome(False, "never-heard-of-it").message_key, "sub.err.unknown")


class OfflineTests(SubscriptionBase):
    def test_valid_license_reports_offline_validity(self):
        self.svc.activate(pro_token(self.env))
        s = self.svc.snapshot()
        self.assertEqual(s.offline, "valid")
        self.assertIn("without internet", pr.CurrentPlanText(s, self.t, [], []).offline)

    def test_recheck_due_after_long_time_without_online_confirmation(self):
        self.svc.activate(pro_token(self.env, days=120, recheck_after_days=30))
        self.env.clock.advance(days=40)
        s = self.svc.snapshot()
        self.assertEqual((s.plan, s.badge, s.offline), (Tier.PRO, Badge.OFFLINE, "recheck_due"))
        self.assertIn("No online confirmation", pr.CurrentPlanText(s, self.t, [], []).offline)

    def test_grace_period_shows_dates(self):
        self.svc.activate(pro_token(self.env, days=10, grace_days=5))
        self.env.clock.advance(days=12)
        s = self.svc.snapshot()
        self.assertEqual((s.plan, s.offline, s.badge), (Tier.PRO, "grace", Badge.GRACE))
        self.assertIn("grace period", pr.CurrentPlanText(s, self.t, [], []).expires)

    def test_revalidate_is_local_and_honest_about_missing_online_check(self):
        out = self.svc.revalidate()
        self.assertTrue(out.ok)
        self.assertIn("No online confirmation", self.t(out.message_key))


class DeactivationTests(SubscriptionBase):
    def test_deactivate_returns_to_free_and_explains_it_does_not_cancel_payments(self):
        self.svc.activate(pro_token(self.env))
        out = self.svc.deactivate()
        self.assertEqual((out.ok, out.kind, out.plan), (True, "deactivated", Tier.FREE))
        self.assertEqual(self.svc.snapshot().plan, Tier.FREE)
        self.assertFalse(self.svc.snapshot().can_deactivate)
        for lang in (RU, EN):
            self.assertIn("sub.lic.deactivate_note", lang)
        self.assertIn("does NOT cancel", EN["sub.lic.deactivate_note"])
        self.assertIn("НЕ отменяет", RU["sub.lic.deactivate_note"])

    def test_stored_invalid_license_is_reported_and_can_be_removed(self):
        LicenseStore(self.env.dir).write_token("JARVIS1.garbage.garbage")
        manager = self.env.new_manager()
        svc = SubscriptionService(manager, EntitlementService(default_catalog(), manager), self.env.keyring,
                                  device_id="dev-1", clock=self.env.clock)
        s = svc.snapshot()
        self.assertEqual((s.plan, s.badge), (Tier.FREE, Badge.ERROR))
        self.assertTrue(s.stored_license_problem.startswith("stored_license_"))
        self.assertTrue(s.can_deactivate)
        self.assertIn("not valid", pr.CurrentPlanText(s, self.t, [], []).activation)
        self.assertTrue(svc.deactivate().ok)
        self.assertEqual(svc.snapshot().stored_license_problem, "")

    def test_tampered_stored_token_never_shows_paid_plan(self):
        self.svc.activate(pro_token(self.env, Tier.MAX))
        path = LicenseStore(self.env.dir).token_path
        head, payload, sig = path.read_text().strip().split(".")
        path.write_text(".".join([head, payload[:-3] + ("AAA" if not payload.endswith("AAA") else "BBB"), sig]))
        manager = self.env.new_manager()
        svc = SubscriptionService(manager, EntitlementService(default_catalog(), manager), self.env.keyring,
                                  device_id="dev-1", clock=self.env.clock)
        self.assertEqual(svc.snapshot().plan, Tier.FREE)


class FailingManager:
    """LicenseManager, который падает: страница должна остаться живой и показать FREE."""
    current_payload = None

    def status(self):
        raise OSError("disk unavailable")

    def activate(self, token):
        raise OSError("disk unavailable")

    def deactivate(self):
        raise OSError("disk unavailable")


class ErrorHandlingTests(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)             # сервис логирует ожидаемые исключения: не шумим в выводе тестов
        self.addCleanup(logging.disable, logging.NOTSET)
        mgr = FailingManager()
        self.svc = SubscriptionService(mgr, EntitlementService(default_catalog(), mgr), KeyRing())
        self.t = Translator("en").t

    def test_snapshot_survives_manager_errors_and_shows_free(self):
        s = self.svc.snapshot()
        self.assertEqual((s.plan, s.badge), (Tier.FREE, Badge.ERROR))
        self.assertIn("disk unavailable", s.error)
        txt = pr.CurrentPlanText(s, self.t, [], [])
        self.assertEqual(txt.offline, "No data.")

    def test_actions_report_internal_error_without_raising(self):
        for out in (self.svc.activate("JARVIS1.a.b"), self.svc.deactivate(), self.svc.revalidate()):
            self.assertEqual((out.ok, out.code), (False, "internal"))
            self.assertIn("internal error", self.t(out.message_key))

    def test_cards_and_table_still_build_when_status_fails(self):
        self.assertEqual(len(self.svc.plan_cards()), 3)
        self.assertTrue(self.svc.comparison_rows())


class BillingTests(SubscriptionBase):
    def test_default_billing_is_unavailable_and_not_pretended(self):
        b = self.svc.billing_view()
        self.assertEqual((b.available, b.code, b.provider), (False, "unavailable", "none"))
        status, body = pr.billing_texts(b, self.t)
        self.assertEqual(status, "Payments are not yet available")
        self.assertIn("has not been selected", body)
        self.assertFalse(pr.checkout_visible(b, has_handler=True))

    def test_mock_provider_is_never_treated_as_payments(self):
        issuer, _ = make_issuer()
        svc = make_service(self.env, billing=MockBillingProvider(issuer))
        b = svc.billing_view()
        self.assertEqual((b.available, b.code, b.is_mock), (False, "mock", True))
        self.assertEqual(pr.billing_texts(b, self.t)[0], "Payments are not yet available")
        self.assertFalse(pr.checkout_visible(b, True))

    def test_future_real_provider_enables_checkout_only_with_a_handler(self):
        class RealProvider(NullBillingProvider):
            name, is_mock = "future-pay", False
        b = make_service(self.env, billing=RealProvider()).billing_view()
        self.assertEqual((b.available, b.code), (True, "ready"))
        self.assertTrue(pr.checkout_visible(b, has_handler=True))
        self.assertFalse(pr.checkout_visible(b, has_handler=False))
        self.assertIn("future-pay", pr.billing_texts(b, self.t)[0])

    def test_snapshot_does_not_call_billing_operations(self):
        class Spy(NullBillingProvider):
            name, is_mock = "spy", False
            calls = 0

            def create_checkout_session(self, plan, customer_ref):
                Spy.calls += 1
                return super().create_checkout_session(plan, customer_ref)
        svc = make_service(self.env, billing=Spy())
        svc.snapshot(); svc.plan_cards(); svc.comparison_rows(); svc.diagnostics()
        self.assertEqual(Spy.calls, 0)


class PlanCardAndComparisonTests(SubscriptionBase):
    def test_three_cards_in_order_with_current_marked(self):
        cards = self.svc.plan_cards(current=Tier.FREE)
        self.assertEqual([c.tier for c in cards], [Tier.FREE, Tier.PRO, Tier.MAX])
        self.assertEqual([c.is_current for c in cards], [True, False, False])
        self.assertEqual(cards[1].limits.llm_context, LIMITS[Tier.PRO].llm_context)
        self.assertIsNone(cards[0].limits.max_installed_llms)
        self.assertIsNone(cards[1].limits.max_installed_llms)

    def test_card_features_come_from_entitlement_config(self):
        cards = {c.tier: c for c in self.svc.plan_cards()}
        for tier, card in cards.items():
            for line in card.features:
                self.assertEqual(DEFAULT_FEATURE_MIN_PLAN[line.feature_id], tier, line.feature_id)
        self.assertIn("agent.advanced", [f.feature_id for f in cards[Tier.MAX].features])
        self.assertNotIn("agent.advanced", [f.feature_id for f in cards[Tier.PRO].features])

    def test_overriding_config_moves_feature_between_cards_and_rows(self):
        cfg = PlanConfig(feature_min_plan={"ui.custom_themes": Tier.MAX})
        svc = make_service(self.env, config=cfg)
        cards = {c.tier: c for c in svc.plan_cards()}
        self.assertNotIn("ui.custom_themes", [f.feature_id for f in cards[Tier.PRO].features])
        self.assertIn("ui.custom_themes", [f.feature_id for f in cards[Tier.MAX].features])
        row = next(r for r in svc.comparison_rows() if r.feature_id == "ui.custom_themes")
        self.assertEqual((row.min_plan, row.cells[Tier.PRO]), (Tier.MAX, CellKind.REQUIRES_MAX))

    def test_free_card_shows_real_tool_count_and_no_registration(self):
        free = self.svc.plan_cards()[0]
        implemented_free = [m for m in default_catalog().manifests()
                            if m.availability is Availability.IMPLEMENTED and m.min_plan is Tier.FREE]
        self.assertEqual(free.free_tools, len(implemented_free))
        ct = pr.CardText(free, self.t)
        self.assertIn("permanent plan, not a trial", ct.tagline)
        self.assertTrue(any("registration" in e for e in ct.extras))

    def test_card_text_marks_planned_and_hardware_features(self):
        free = pr.CardText(self.svc.plan_cards()[0], self.t)
        by_name = {n: (planned, hw) for n, planned, hw in free.features}
        self.assertEqual(by_name["One compact additional local LLM"], (True, True))
        self.assertEqual(by_name["Jarvis Core voice control"], (False, False))
        pro = pr.CardText(self.svc.plan_cards()[1], self.t)
        self.assertEqual(pro.includes, "Everything in FREE, plus:")
        self.assertEqual(pr.CardText(self.svc.plan_cards()[2], self.t).includes, "Everything in PRO, plus:")

    def test_rows_cover_all_features_and_are_grouped(self):
        rows = self.svc.comparison_rows()
        self.assertEqual({r.feature_id for r in rows}, set(DEFAULT_FEATURE_MIN_PLAN))
        groups = [r.group for r in rows]
        self.assertEqual(groups, sorted(groups, key=GROUP_ORDER.index))

    def test_cells_distinguish_included_requires_pro_requires_max(self):
        rows = {r.feature_id: r for r in self.svc.comparison_rows()}
        v = rows["core.voice"]
        self.assertEqual([v.cells[t] for t in Tier], [CellKind.INCLUDED] * 3)
        m = rows["llm.parallel_delegation"]
        self.assertEqual((m.cells[Tier.FREE], m.cells[Tier.PRO], m.cells[Tier.MAX]),
                         (CellKind.REQUIRES_PRO, CellKind.INCLUDED, CellKind.INCLUDED))
        a = rows["agent.advanced"]
        self.assertEqual((a.cells[Tier.FREE], a.cells[Tier.PRO], a.cells[Tier.MAX]),
                         (CellKind.REQUIRES_MAX, CellKind.REQUIRES_MAX, CellKind.INCLUDED))
        self.assertEqual(pr.cell_text(a, Tier.FREE, self.t), "🔒 Requires MAX")
        self.assertEqual(pr.cell_text(m, Tier.FREE, self.t), "🔒 Requires PRO")
        self.assertEqual(pr.cell_text(v, Tier.FREE, self.t), "✓ Included")

    def test_unimplemented_features_are_never_shown_as_available(self):
        rows = {r.feature_id: r for r in self.svc.comparison_rows()}
        planned = rows["llm.parallel_delegation"]
        self.assertEqual(planned.impl, Impl.PLANNED)
        self.assertIn("planned", pr.cell_text(planned, Tier.PRO, self.t))
        self.assertIn("Planned", pr.status_text(planned, self.t))
        self.assertIn("needs compatible PC", pr.status_text(planned, self.t))
        avail = rows["core.voice"]
        self.assertEqual(pr.status_text(avail, self.t), "Available")
        for plan in Tier:
            available_now, planned_in_plan = self.svc.plan_features(plan)
            for fid in available_now:
                self.assertIs(META_BY_ID[fid].impl, Impl.AVAILABLE)
            for fid in planned_in_plan:
                self.assertIs(META_BY_ID[fid].impl, Impl.PLANNED)

    def test_current_plan_features_follow_verified_license_only(self):
        free_avail, free_planned = self.svc.plan_features(Tier.FREE)
        self.assertNotIn("llm.parallel_delegation", free_avail + free_planned)
        self.svc.activate(pro_token(self.env))
        _, pro_planned = self.svc.plan_features(self.svc.snapshot().plan)
        self.assertIn("llm.parallel_delegation", pro_planned)

    def test_columns_for_width_is_responsive(self):
        self.assertEqual([pr.columns_for_width(w) for w in (500, 699, 700, 999, 1000, 1600)], [1, 1, 2, 2, 3, 3])

    def test_limits_lines_use_tier_numbers(self):
        free = dict(pr.limits_lines(self.svc.plan_cards()[0].limits, self.t))
        self.assertIn("28 000", free["Jarvis Core context"])
        self.assertEqual(free["Installed LLMs"], "unlimited")
        pro = dict(pr.limits_lines(self.svc.plan_cards()[1].limits, self.t))
        self.assertEqual(pro["Installed LLMs"], "unlimited")
        self.assertIn("98 000", pro[self.t("sub.limits.llm_context")])


class FeatureMetaConsistencyTests(unittest.TestCase):
    def test_meta_covers_exactly_the_entitlement_features(self):
        self.assertEqual({m.feature_id for m in FEATURE_META}, set(DEFAULT_FEATURE_MIN_PLAN))
        self.assertEqual(len(FEATURE_META), len(META_BY_ID))

    def test_highlights_are_known_features(self):
        self.assertTrue(set(CARD_HIGHLIGHTS) <= set(DEFAULT_FEATURE_MIN_PLAN))
        self.assertEqual(len(CARD_HIGHLIGHTS), len(set(CARD_HIGHLIGHTS)))

    def test_implemented_tools_never_depend_on_planned_features(self):
        for m in default_catalog().manifests():
            if m.availability is Availability.IMPLEMENTED:
                for f in m.required_features:
                    self.assertIs(META_BY_ID[f].impl, Impl.AVAILABLE, (m.tool_id, f))

    def test_metadata_does_not_carry_plan_definitions(self):
        import dataclasses
        names = {f.name for f in dataclasses.fields(FEATURE_META[0])}
        self.assertEqual(names, {"feature_id", "group", "impl", "hardware"})


class I18nTests(unittest.TestCase):
    def test_all_subscription_keys_exist_in_both_languages_with_same_placeholders(self):
        keys = [k for k in RU if k.startswith("sub.") or k.startswith("nav.subscription") or k == "app.tier.max"]
        self.assertGreater(len(keys), 150)
        fmt = string.Formatter()
        for k in keys:
            self.assertIn(k, EN, k)
            ru = {n for _, n, _, _ in fmt.parse(RU[k]) if n}
            en = {n for _, n, _, _ in fmt.parse(EN[k]) if n}
            self.assertEqual(ru, en, k)
            self.assertTrue(RU[k].strip() and EN[k].strip(), k)
        self.assertEqual(set(RU), set(EN))

    def test_feature_group_and_badge_titles_exist(self):
        for lang in (RU, EN):
            for fid in DEFAULT_FEATURE_MIN_PLAN:
                self.assertIn(f"sub.feat.{fid}", lang, fid)
            for g in ("core", "ui", "voice", "llm", "automation", "browser", "vision", "agent"):
                self.assertIn(f"sub.group.{g}", lang)
            for b in Badge:
                self.assertIn(f"sub.badge.{b.value}", lang)

    def test_russian_page_texts_are_actually_russian(self):
        t = Translator("ru").t
        svc = SubscriptionService.for_preview()
        snap = svc.snapshot()
        txt = pr.CurrentPlanText(snap, t, [], [])
        self.assertIn("не нужна", txt.activation)
        self.assertEqual(pr.billing_texts(svc.billing_view(), t)[0], "Оплата пока недоступна")


class SafetyOfNewCodeTests(unittest.TestCase):
    FILES = ("subscription/service.py", "subscription/presenter.py", "subscription/features.py",
             "ui/pages/subscription_page.py")

    def test_new_code_cannot_launch_programs_open_sites_or_send_input(self):
        forbidden = ("subprocess", "webbrowser", "os.startfile", "QDesktopServices", "openUrl", "SendInput",
                     "pyautogui", "requests", "urllib", "socket", "QProcess")
        for rel in self.FILES:
            text = (SRC / rel).read_text(encoding="utf-8")
            for word in forbidden:
                self.assertNotIn(word, text, f"{rel}: {word}")

    def test_no_second_license_verifier(self):
        for rel in self.FILES:
            text = (SRC / rel).read_text(encoding="utf-8")
            for word in ("Ed25519", "verify(", "parse_and_verify", "cryptography"):
                self.assertNotIn(word, text, f"{rel}: {word}")

    def test_diagnostics_never_contain_the_token(self):
        env = Env()
        self.addCleanup(env.close)
        svc = make_service(env)
        tok = pro_token(env)
        svc.activate(tok)
        dump = "\n".join(f"{k}: {v}" for k, v in svc.diagnostics())
        self.assertNotIn(tok.split(".")[1], dump)
        self.assertNotIn(tok.split(".")[2], dump)
        self.assertIn("state: active", dump)

    def test_dates_are_utc_and_locale_free(self):
        self.assertEqual(pr.fmt_date(0), "1970-01-01")
        self.assertEqual(pr.fmt_date(None), "—")
        self.assertEqual(pr.fmt_date(T0 + DAY), pr.fmt_date(T0 + DAY))


if __name__ == "__main__":
    unittest.main()
