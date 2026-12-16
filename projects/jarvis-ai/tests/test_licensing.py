import json
import unittest

from jarvisai.licensing.evaluator import evaluate
from jarvisai.licensing.issuer import LicenseIssuer, generate_keypair
from jarvisai.licensing.manager import LicenseManager
from jarvisai.licensing.model import DAY, LicenseError, LicensePayload, LicenseState as S
from jarvisai.licensing.store import LicenseStore
from jarvisai.licensing.tiers import Tier
from jarvisai.licensing.tokens import (DOMAIN, KeyRing, b64u_decode, b64u_encode, default_keyring,
                                       parse_and_verify)
from tests.license_helpers import T0, Env, make_issuer


class TokenTests(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)

    def _token(self, **kw):
        base = dict(license_id="L1", plan=Tier.PRO, issued_at=T0, duration_days=30)
        base.update(kw)
        return self.env.issuer.issue(**base)

    def test_valid_signature_roundtrip(self):
        v = parse_and_verify(self._token(), self.env.keyring)
        self.assertEqual(v.payload.license_id, "L1")
        self.assertEqual(v.payload.plan, Tier.PRO)
        self.assertTrue(v.key.is_test)

    def test_tampered_payload_is_rejected(self):
        head, payload, sig = self._token(plan=Tier.PRO).split(".")
        data = json.loads(b64u_decode(payload))
        data["plan"] = "max"
        forged = ".".join([head, b64u_encode(json.dumps(data).encode()), sig])
        with self.assertRaises(LicenseError) as cm:
            parse_and_verify(forged, self.env.keyring)
        self.assertEqual(cm.exception.code, "bad_signature")

    def test_signature_from_untrusted_key_is_rejected(self):
        other, _ = make_issuer(kid="test-key")        # тот же kid, другой ключ
        tok = other.issue(license_id="L1", plan=Tier.MAX, issued_at=T0, duration_days=30)
        with self.assertRaises(LicenseError) as cm:
            parse_and_verify(tok, self.env.keyring)
        self.assertEqual(cm.exception.code, "bad_signature")

    def test_unknown_kid(self):
        other, _ = make_issuer(kid="someone-else")
        tok = other.issue(license_id="L1", plan=Tier.PRO, issued_at=T0, duration_days=30)
        with self.assertRaises(LicenseError) as cm:
            parse_and_verify(tok, self.env.keyring)
        self.assertEqual(cm.exception.code, "unknown_key")

    def test_garbage_inputs(self):
        for bad in ("", "abc", "JARVIS1.x.y", "JARVIS1.!!!.???", "OTHER.a.b", "JARVIS1." + "A" * 20000, None, 5):
            with self.assertRaises(LicenseError, msg=str(bad)[:20]):
                parse_and_verify(bad, self.env.keyring)  # type: ignore[arg-type]

    def test_signature_is_domain_separated(self):
        # подпись над «голым» payload без DOMAIN не должна приниматься
        priv, pub = generate_keypair()
        from jarvisai.licensing.tokens import TrustedKey
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        ring = KeyRing([TrustedKey("k", Ed25519PublicKey.from_public_bytes(b64u_decode(pub)))])
        raw = json.dumps({"typ": "license", "kid": "k"}).encode()
        tok = f"JARVIS1.{b64u_encode(raw)}.{b64u_encode(priv.sign(raw))}"
        with self.assertRaises(LicenseError) as cm:
            parse_and_verify(tok, ring)
        self.assertEqual(cm.exception.code, "bad_signature")
        self.assertTrue(DOMAIN.endswith(b"\n"))

    def test_free_plan_cannot_be_licensed(self):
        with self.assertRaises(LicenseError) as cm:
            parse_and_verify(self.env.issuer.issue(license_id="x", plan=Tier.FREE, issued_at=T0, duration_days=1),
                             self.env.keyring)
        self.assertEqual(cm.exception.code, "unsupported_plan")

    def test_shipped_keyring_has_no_private_material(self):
        # Поставляется только development-ПУБЛИЧНЫЙ ключ; в production-сборке он не доверяется.
        self.assertEqual(len(default_keyring(development_build=False)), 0)
        ring = default_keyring(development_build=True)
        self.assertTrue(all(ring.get(k).is_test for k in ring.kids()))
        from pathlib import Path
        import jarvisai.licensing as pkg
        for f in Path(pkg.__file__).parent.rglob("*"):
            if f.is_file():
                self.assertNotIn(b"PRIVATE KEY", f.read_bytes(), str(f))


class EvaluatorTests(unittest.TestCase):
    def payload(self, **kw):
        base = dict(license_id="L", plan=Tier.PRO, status="active", issued_at=T0, expires_at=T0 + 30 * DAY,
                    kid="k", grace_days=7)
        base.update(kw)
        return LicensePayload(**base)

    def test_no_license_is_free(self):
        st = evaluate(None, T0)
        self.assertEqual((st.state, st.plan), (S.FREE, Tier.FREE))

    def test_active_trial_cancelled_past_due(self):
        for status, state in (("active", S.ACTIVE), ("trial", S.TRIAL), ("cancelled", S.CANCELLED),
                              ("past_due", S.PAST_DUE)):
            st = evaluate(self.payload(status=status), T0 + DAY)
            self.assertEqual(st.state, state, status)
            self.assertEqual(st.plan, Tier.PRO)

    def test_expiry_boundary_and_grace(self):
        p = self.payload()
        self.assertEqual(evaluate(p, p.expires_at - 1).state, S.ACTIVE)
        self.assertEqual(evaluate(p, p.expires_at).state, S.GRACE_PERIOD)
        self.assertEqual(evaluate(p, p.expires_at).plan, Tier.PRO)
        self.assertEqual(evaluate(p, p.expires_at + 7 * DAY - 1).state, S.GRACE_PERIOD)
        st = evaluate(p, p.expires_at + 7 * DAY)
        self.assertEqual((st.state, st.plan), (S.EXPIRED, Tier.FREE))

    def test_cancelled_and_trial_have_no_grace(self):
        for status in ("cancelled", "trial"):
            p = self.payload(status=status)
            st = evaluate(p, p.expires_at)
            self.assertEqual((st.state, st.plan), (S.EXPIRED, Tier.FREE), status)

    def test_past_due_gets_grace(self):
        p = self.payload(status="past_due")
        self.assertEqual(evaluate(p, p.expires_at + DAY).state, S.GRACE_PERIOD)

    def test_revoked_drops_to_free(self):
        st = evaluate(self.payload(), T0, revoked=frozenset({"L"}))
        self.assertEqual((st.state, st.plan), (S.REVOKED, Tier.FREE))

    def test_device_binding(self):
        p = self.payload(device_id="A")
        self.assertEqual(evaluate(p, T0, device_id="A").plan, Tier.PRO)
        st = evaluate(p, T0, device_id="B")
        self.assertEqual((st.plan, st.reason), (Tier.FREE, "wrong_device"))

    def test_not_yet_valid(self):
        st = evaluate(self.payload(starts_at=T0 + DAY, expires_at=T0 + 10 * DAY), T0)
        self.assertEqual((st.plan, st.reason), (Tier.FREE, "not_yet_valid"))

    def test_offline_valid_when_recheck_overdue_but_access_kept(self):
        p = self.payload(recheck_after_days=7)
        self.assertEqual(evaluate(p, T0 + 6 * DAY).state, S.ACTIVE)
        st = evaluate(p, T0 + 8 * DAY)
        self.assertEqual((st.state, st.plan), (S.OFFLINE_VALID, Tier.PRO))
        self.assertEqual(evaluate(p, T0 + 8 * DAY, last_online_check=T0 + 7 * DAY).state, S.ACTIVE)

    def test_offline_max_days_limits_access(self):
        p = self.payload(offline_max_days=10)
        self.assertEqual(evaluate(p, T0 + 9 * DAY).plan, Tier.PRO)
        self.assertEqual(evaluate(p, T0 + 10 * DAY).state, S.GRACE_PERIOD)
        self.assertEqual(evaluate(p, T0 + 17 * DAY).state, S.EXPIRED)
        # онлайн-подтверждение продлевает окно
        self.assertEqual(evaluate(p, T0 + 15 * DAY, last_online_check=T0 + 14 * DAY).state, S.ACTIVE)


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.m = self.env.manager
        self.i = self.env.issuer
        self.clock = self.env.clock

    def issue(self, **kw):
        base = dict(license_id="L1", plan=Tier.PRO, issued_at=self.clock.now, duration_days=30)
        base.update(kw)
        return self.i.issue(**base)

    def test_starts_free_without_registration(self):
        st = self.m.status()
        self.assertEqual((st.state, st.plan), (S.FREE, Tier.FREE))

    def test_activate_persists_across_restart(self):
        res = self.m.activate(self.issue())
        self.assertTrue(res.ok)
        self.assertEqual(res.kind, "activated")
        self.assertEqual(self.env.new_manager().status().plan, Tier.PRO)

    def test_status_is_marked_test_for_development_key(self):
        self.m.activate(self.issue())
        self.assertTrue(self.m.status().is_test)

    def test_production_key_is_not_test(self):
        env = Env(purpose="production")
        self.addCleanup(env.close)
        env.manager.activate(env.issuer.issue(license_id="L", plan=Tier.PRO, issued_at=T0, duration_days=5))
        self.assertFalse(env.manager.status().is_test)

    def test_rejects_forged_and_leaves_state_untouched(self):
        other, _ = make_issuer()
        res = self.m.activate(other.issue(license_id="L9", plan=Tier.MAX, issued_at=T0, duration_days=30))
        self.assertFalse(res.ok)
        self.assertEqual(self.m.status().plan, Tier.FREE)
        self.assertIsNone(self.env.new_manager().current_payload)

    def test_rejects_already_expired_token(self):
        res = self.m.activate(self.issue(issued_at=T0 - 60 * DAY, duration_days=30))
        self.assertEqual((res.ok, res.code), (False, "expired"))

    def test_wrong_device_rejected(self):
        res = self.m.activate(self.issue(device_id="other-machine"))
        self.assertEqual((res.ok, res.code), (False, "wrong_device"))
        self.assertTrue(self.m.activate(self.issue(device_id="dev-1")).ok)

    def test_expiry_over_time_and_offline_operation(self):
        self.m.activate(self.issue())
        self.clock.advance(days=29)
        self.assertEqual(self.m.status().state, S.ACTIVE)            # без сети и бэкенда
        self.clock.advance(days=2)
        self.assertEqual(self.m.status().state, S.GRACE_PERIOD)
        self.clock.advance(days=7)
        st = self.m.status()
        self.assertEqual((st.state, st.plan), (S.EXPIRED, Tier.FREE))

    def test_renewal_upgrade_downgrade_cancel(self):
        self.m.activate(self.issue(seq=1))
        r = self.m.activate(self.issue(seq=2, duration_days=60))
        self.assertEqual(r.kind, "renewed")
        r = self.m.activate(self.issue(seq=3, duration_days=60, plan=Tier.MAX))
        self.assertEqual((r.kind, self.m.plan()), ("upgraded", Tier.MAX))
        r = self.m.activate(self.issue(seq=4, duration_days=60, plan=Tier.PRO))
        self.assertEqual((r.kind, self.m.plan()), ("downgraded", Tier.PRO))
        r = self.m.activate(self.issue(seq=5, duration_days=60, plan=Tier.PRO, status="cancelled"))
        self.assertEqual((r.kind, self.m.status().state, self.m.plan()), ("cancelled", S.CANCELLED, Tier.PRO))

    def test_rollback_to_older_token_is_refused(self):
        self.m.activate(self.issue(seq=1, plan=Tier.PRO))
        self.m.activate(self.issue(seq=2, plan=Tier.MAX))
        res = self.m.activate(self.issue(seq=1, plan=Tier.PRO, duration_days=300))
        self.assertEqual((res.ok, res.code), (False, "stale"))
        self.assertEqual(self.m.plan(), Tier.MAX)

    def test_reactivating_same_token_is_idempotent(self):
        tok = self.issue()
        self.m.activate(tok)
        self.assertEqual(self.m.activate(tok).kind, "unchanged")

    def test_revocation_downgrades_and_blocks_reactivation(self):
        tok = self.issue()
        self.m.activate(tok)
        res = self.m.apply_revocation(self.i.revoke("L1", self.clock.now, "refund"))
        self.assertTrue(res.ok)
        st = self.m.status()
        self.assertEqual((st.state, st.plan), (S.REVOKED, Tier.FREE))
        self.assertEqual(self.env.new_manager().status().state, S.REVOKED)       # переживает перезапуск
        self.assertEqual(self.m.activate(tok).code, "revoked")

    def test_forged_revocation_is_ignored(self):
        self.m.activate(self.issue())
        other, _ = make_issuer()
        self.assertFalse(self.m.apply_revocation(other.revoke("L1", T0)).ok)
        self.assertEqual(self.m.plan(), Tier.PRO)

    def test_license_token_is_not_a_revocation_and_vice_versa(self):
        self.assertEqual(self.m.apply_revocation(self.issue()).code, "wrong_type")
        self.assertEqual(self.m.activate(self.i.revoke("L1", T0)).code, "wrong_type")

    def test_deactivate_returns_to_free(self):
        self.m.activate(self.issue())
        self.assertEqual(self.m.deactivate().plan, Tier.FREE)
        self.assertIsNone(self.env.new_manager().current_payload)

    def test_clock_rollback_does_not_extend_license(self):
        self.m.activate(self.issue())
        self.clock.advance(days=33)
        self.assertEqual(self.m.status().state, S.GRACE_PERIOD)   # заодно запоминает время
        self.clock.now = T0                                        # пользователь откатил часы
        st = self.m.status()
        self.assertTrue(st.clock_adjusted)
        self.assertEqual(st.state, S.GRACE_PERIOD)
        self.assertEqual(self.env.new_manager().status().state, S.GRACE_PERIOD)   # и после перезапуска

    def test_small_clock_skew_is_tolerated(self):
        self.m.activate(self.issue())
        self.m.status()
        self.clock.advance(seconds=-60)
        self.assertFalse(self.m.status().clock_adjusted)

    def test_corrupted_stored_license_falls_back_to_free(self):
        self.m.activate(self.issue())
        self.env.dir.joinpath("license.token").write_text("JARVIS1.broken.broken", encoding="utf-8")
        st = self.env.new_manager().status()
        self.assertEqual((st.state, st.plan), (S.FREE, Tier.FREE))
        self.assertTrue(st.reason.startswith("stored_license_"))

    def test_edited_stored_license_falls_back_to_free(self):
        self.m.activate(self.issue(plan=Tier.PRO))
        p = self.env.dir / "license.token"
        head, payload, sig = p.read_text().strip().split(".")
        d = json.loads(b64u_decode(payload)); d["plan"] = "max"
        p.write_text(".".join([head, b64u_encode(json.dumps(d).encode()), sig]))
        self.assertEqual(self.env.new_manager().plan(), Tier.FREE)

    def test_corrupted_state_file_is_survivable(self):
        self.m.activate(self.issue())
        self.env.dir.joinpath("state.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(self.env.new_manager().plan(), Tier.PRO)

    def test_online_check_updates_offline_state(self):
        self.m.activate(self.issue(recheck_after_days=5))
        self.clock.advance(days=6)
        self.assertEqual(self.m.status().state, S.OFFLINE_VALID)
        self.m.record_online_check()
        self.assertEqual(self.m.status().state, S.ACTIVE)

    def test_no_stray_temp_files_after_writes(self):
        self.m.activate(self.issue())
        self.assertEqual([p.name for p in self.env.dir.glob("*.tmp")], [])

    def test_empty_keyring_means_nothing_can_be_activated(self):
        m = LicenseManager(LicenseStore(self.env.dir / "x"), KeyRing(), clock=self.clock)
        self.assertEqual(m.activate(self.issue()).code, "unknown_key")
        self.assertEqual(m.plan(), Tier.FREE)


if __name__ == "__main__":
    unittest.main()
