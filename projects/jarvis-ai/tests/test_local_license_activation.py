"""Local PRO/MAX development-license activation: end to end through the REAL licensing stack.

Nothing here mocks LicenseManager / EntitlementService / ExecutionEngine: licenses are signed by a
throw-away development key, written to a temporary store and verified by the production code path.
No Windows or Qt is required (the Subscription page calls SubscriptionService, which is tested here).
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization

from jarvisai.chat.code_recognition.models import CodeLanguage as L, SourceOrigin as O
from jarvisai.entitlements.service import EntitlementService
from jarvisai.execution import ErrorCode, ExecutionConfig, ExecutionEngine, ExecutionRequest
from jarvisai.licensing import dev_issuer
from jarvisai.licensing.dev_issuer import DevIssuanceDisabled, DevIssuanceError, issue_dev_license
from jarvisai.licensing.issuer import generate_keypair, public_key_file
from jarvisai.licensing.manager import LicenseManager
from jarvisai.licensing.model import DAY, LicenseState
from jarvisai.licensing.store import LicenseStore
from jarvisai.licensing.tiers import Tier
from jarvisai.licensing.tokens import KeyRing, b64u_decode, b64u_encode, default_keyring, parse_and_verify
from jarvisai.subscription.service import SubscriptionService
from jarvisai.tools.catalog import default_catalog
from tests.license_helpers import T0, Clock

REPO = Path(__file__).resolve().parents[1]
CODE_TOOL = "code.run_python"


class Sandbox:
    """Temp directory with: dev signing key (outside the project), public key dir, license store dir."""

    def __init__(self, purpose: str = "development", kid: str = "dev-test-1") -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis-localdev-")).resolve()
        self.kid = kid
        self.keys_dir = self.tmp / "private"
        self.pub_dir = self.tmp / "public_keys"
        self.store_dir = self.tmp / "appdata" / "license"
        self.keys_dir.mkdir()
        self.pub_dir.mkdir()
        priv, pub = generate_keypair()
        self.key_path = self.keys_dir / f"{kid}.private.pem"
        self.key_path.write_bytes(priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                     serialization.NoEncryption()))
        (self.pub_dir / f"{kid}.pub.json").write_text(public_key_file(kid, pub, purpose), encoding="utf-8")
        self.clock = Clock(T0)
        self.keyring = KeyRing.from_directory(self.pub_dir)

    def token(self, plan: Tier, **kw) -> str:
        kw.setdefault("now", T0)
        return issue_dev_license(self.key_path, plan=plan, build_channel="development",
                                 public_keys_dir=self.pub_dir, project_root=REPO, **kw)

    def manager(self, keyring: KeyRing | None = None) -> LicenseManager:
        """A fresh LicenseManager over the same store == an application restart."""
        ring = self.keyring if keyring is None else keyring        # an EMPTY KeyRing is falsy: no `or`
        return LicenseManager(LicenseStore(self.store_dir), ring, clock=self.clock,
                              device_id="dev-machine")

    def service(self, manager: LicenseManager | None = None) -> SubscriptionService:
        m = manager or self.manager()
        return SubscriptionService(m, EntitlementService(default_catalog(), m), self.keyring,
                                   device_id="dev-machine", clock=self.clock)

    def close(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.sb = Sandbox()
        self.addCleanup(self.sb.close)


class ActivationTests(Base):
    def test_valid_pro_license_activates(self):
        svc = self.sb.service()
        out = svc.activate(self.sb.token(Tier.PRO))
        self.assertTrue(out.ok, out)
        self.assertEqual(out.plan, Tier.PRO)
        snap = svc.snapshot()
        self.assertEqual((snap.plan, snap.activated, snap.is_test), (Tier.PRO, True, True))   # dev key => TEST badge
        self.assertEqual(snap.state, LicenseState.ACTIVE)

    def test_valid_max_license_activates(self):
        svc = self.sb.service()
        out = svc.activate(self.sb.token(Tier.MAX))
        self.assertTrue(out.ok, out)
        self.assertEqual((svc.snapshot().plan, out.plan), (Tier.MAX, Tier.MAX))

    def test_dev_license_does_not_expire_during_development(self):
        svc = self.sb.service()
        self.assertTrue(svc.activate(self.sb.token(Tier.PRO)).ok)
        self.sb.clock.advance(days=365 * 20)
        self.assertEqual(svc.snapshot().plan, Tier.PRO)

    def test_invalid_license_strings_are_rejected(self):
        svc = self.sb.service()
        for bad in ("", "   ", "PRO-TEST-123", "JARVIS1.only-two", "JARVIS1.@@@.@@@", "x" * 20_000):
            out = svc.activate(bad)
            self.assertFalse(out.ok, bad[:20])
            self.assertEqual(svc.snapshot().plan, Tier.FREE)
        self.assertEqual(svc.activate("PRO-TEST-123").code, "malformed")
        self.assertEqual(svc.activate("").code, "empty")

    def test_tampered_signature_is_rejected(self):
        svc = self.sb.service()
        head, payload, sig = self.sb.token(Tier.PRO).split(".")
        data = json.loads(b64u_decode(payload))
        data["plan"] = "max"                                   # privilege escalation attempt
        forged = ".".join([head, b64u_encode(json.dumps(data).encode()), sig])
        out = svc.activate(forged)
        self.assertEqual((out.ok, out.code), (False, "bad_signature"))
        self.assertEqual(svc.snapshot().plan, Tier.FREE)
        flipped = ".".join([head, payload, b64u_encode(bytes(64))])
        self.assertEqual(svc.activate(flipped).code, "bad_signature")

    def test_token_from_a_foreign_key_is_rejected(self):
        other = Sandbox(kid="dev-test-1")                      # same kid, different key pair
        self.addCleanup(other.close)
        out = self.sb.service().activate(other.token(Tier.MAX))
        self.assertEqual((out.ok, out.code), (False, "bad_signature"))

    def test_expired_license_is_rejected(self):
        svc = self.sb.service()
        stale = self.sb.token(Tier.PRO, days=10, now=T0 - 60 * DAY)    # ended 50 days before "now"
        out = svc.activate(stale)
        self.assertEqual((out.ok, out.code), (False, "expired"))
        self.assertEqual(svc.snapshot().plan, Tier.FREE)

    def test_license_ending_later_lapses_back_to_free(self):
        svc = self.sb.service()
        self.assertTrue(svc.activate(self.sb.token(Tier.PRO, days=5)).ok)
        self.sb.clock.advance(days=30)                          # beyond expiry + grace
        self.assertEqual((svc.snapshot().plan, svc.snapshot().state), (Tier.FREE, LicenseState.EXPIRED))


class ResultMessageTests(Base):
    def test_activation_messages_name_the_plan(self):
        from jarvisai.i18n.strings import Translator
        svc = self.sb.service()
        for plan in (Tier.PRO, Tier.MAX):
            svc.deactivate()
            out = svc.activate(self.sb.token(plan, license_id=f"DEV-{plan.value}"))
            self.assertEqual(out.message_key, f"sub.ok.plan_{plan.value}")
            for lang in ("en", "ru"):
                text = Translator(lang).t(out.message_key)
                self.assertNotEqual(text, out.message_key)
                self.assertIn(plan.value.upper(), text)
        self.assertEqual(svc.activate("garbage").message_key, "sub.err.malformed")


class PersistenceTests(Base):
    def test_pro_survives_restart(self):
        self.assertTrue(self.sb.service().activate(self.sb.token(Tier.PRO)).ok)
        self.assertTrue((self.sb.store_dir / "license.token").is_file())
        restarted = self.sb.service(self.sb.manager())          # new manager + new services
        self.assertEqual(restarted.snapshot().plan, Tier.PRO)
        self.assertEqual(restarted.entitlements.plan(), Tier.PRO)

    def test_max_is_restored_with_its_entitlements(self):
        self.assertTrue(self.sb.service().activate(self.sb.token(Tier.MAX)).ok)
        ent = self.sb.service(self.sb.manager()).entitlements
        self.assertEqual(ent.plan(), Tier.MAX)
        self.assertTrue(ent.check_tool(CODE_TOOL).allowed)
        self.assertTrue(ent.check_tool("agent.run").allowed)

    def test_return_to_free_removes_entitlements_and_stays_free_after_restart(self):
        svc = self.sb.service()
        self.assertTrue(svc.activate(self.sb.token(Tier.MAX)).ok)
        self.assertTrue(svc.entitlements.check_tool(CODE_TOOL).allowed)
        out = svc.deactivate()
        self.assertEqual((out.ok, out.plan), (True, Tier.FREE))
        self.assertFalse(svc.entitlements.check_tool(CODE_TOOL).allowed)
        self.assertFalse(svc.entitlements.check_tool("agent.run").allowed)
        self.assertEqual(self.sb.service(self.sb.manager()).snapshot().plan, Tier.FREE)

    def test_deactivation_keeps_unrelated_data(self):
        self.sb.store_dir.parent.mkdir(parents=True, exist_ok=True)
        keep = self.sb.store_dir.parent / "history.db"
        keep.write_text("chat", encoding="utf-8")
        settings = self.sb.store_dir.parent / "settings.json"
        settings.write_text("{}", encoding="utf-8")
        svc = self.sb.service()
        svc.activate(self.sb.token(Tier.PRO))
        svc.deactivate()
        self.assertEqual((keep.read_text(), settings.read_text()), ("chat", "{}"))

    def test_corrupted_stored_license_falls_back_to_free(self):
        self.assertTrue(self.sb.service().activate(self.sb.token(Tier.PRO)).ok)
        path = self.sb.store_dir / "license.token"
        path.write_text(path.read_text(encoding="utf-8")[:-12] + "AAAAAAAAAAAA\n", encoding="utf-8")
        svc = self.sb.service(self.sb.manager())
        snap = svc.snapshot()
        self.assertEqual(snap.plan, Tier.FREE)
        self.assertTrue(snap.stored_license_problem.startswith("stored_license_"))
        path.write_bytes(b"\xff\xfe garbage")
        self.assertEqual(self.sb.service(self.sb.manager()).snapshot().plan, Tier.FREE)

    def test_modified_stored_plan_is_not_trusted(self):
        self.assertTrue(self.sb.service().activate(self.sb.token(Tier.PRO)).ok)
        path = self.sb.store_dir / "license.token"
        head, payload, sig = path.read_text(encoding="utf-8").strip().split(".")
        data = json.loads(b64u_decode(payload))
        data["plan"] = "max"
        path.write_text(".".join([head, b64u_encode(json.dumps(data).encode()), sig]), encoding="utf-8")
        self.assertEqual(self.sb.service(self.sb.manager()).snapshot().plan, Tier.FREE)

    def test_state_file_cannot_grant_a_plan(self):
        self.sb.store_dir.mkdir(parents=True)
        (self.sb.store_dir / "state.json").write_text(
            json.dumps({"plan": "max", "tier": "max", "high_water": 0}), encoding="utf-8")
        (self.sb.store_dir.parent / "settings.json").write_text(json.dumps({"plan": "max"}), encoding="utf-8")
        svc = self.sb.service()
        self.assertEqual(svc.snapshot().plan, Tier.FREE)
        self.assertFalse(svc.entitlements.check_tool(CODE_TOOL).allowed)


class CodeExecutionEntitlementTests(Base):
    """The SAME engine instance must follow license changes: no restart, no UI-label shortcut."""

    def setUp(self) -> None:
        super().setUp()
        self.svc = self.sb.service()
        self.engine = ExecutionEngine(self.svc.entitlements,
                                      ExecutionConfig(workspace_base=self.sb.tmp / "code_workspace"))

    def _request(self, code: str = "print('license-ok')") -> ExecutionRequest:
        return ExecutionRequest(code=code, language=L.PYTHON, message_id="m1", origin=O.USER)

    def _run(self):
        req = self._request()
        return self.engine.execute(req, self.engine.approvals.issue(req))

    def _need_python(self):
        if not self.engine.runtime_available(L.PYTHON):
            self.skipTest("no Python runtime discoverable in this environment")

    def test_free_cannot_execute_code(self):
        d = self.svc.entitlements.check_tool(CODE_TOOL)
        self.assertEqual((d.allowed, d.code, d.required_plan), (False, "plan_required", Tier.PRO))
        res = self._run()
        self.assertFalse(res.started)
        self.assertEqual(res.error.code, ErrorCode.ENTITLEMENT_DENIED)

    def test_pro_can_execute_code(self):
        self._need_python()
        self.assertTrue(self.svc.activate(self.sb.token(Tier.PRO)).ok)
        self.assertTrue(self.svc.entitlements.check_tool(CODE_TOOL).allowed)
        res = self._run()
        self.assertTrue(res.success, res)
        self.assertIn("license-ok", res.stdout)

    def test_max_can_execute_code(self):
        self._need_python()
        self.assertTrue(self.svc.activate(self.sb.token(Tier.MAX)).ok)
        res = self._run()
        self.assertTrue(res.success, res)
        self.assertIn("license-ok", res.stdout)

    def test_activation_and_deactivation_apply_immediately_to_a_running_engine(self):
        self.assertEqual(self._run().error.code, ErrorCode.ENTITLEMENT_DENIED)
        self.svc.activate(self.sb.token(Tier.PRO))
        self.assertNotEqual(getattr(self._run().error, "code", None), ErrorCode.ENTITLEMENT_DENIED)
        self.svc.deactivate()
        self.assertEqual(self._run().error.code, ErrorCode.ENTITLEMENT_DENIED)

    def test_safety_checks_unrelated_to_plan_still_apply_on_max(self):
        self.svc.activate(self.sb.token(Tier.MAX))
        res = self.engine.execute(self._request(), None)        # no application-issued approval
        self.assertFalse(res.started)
        self.assertEqual(res.error.code, ErrorCode.NOT_AUTHORIZED)

    def test_changing_a_displayed_plan_does_not_unlock_code_execution(self):
        # There is no API that selects a plan; the only inputs are the signed token and the clock.
        for name in ("set_plan", "select_plan", "choose_plan", "set_tier", "unlock", "set_entitlement_plan"):
            self.assertFalse(hasattr(self.svc, name), name)
            self.assertFalse(hasattr(self.svc.entitlements, name), name)
        # Even if a UI layer displays MAX (MainWindow.set_entitlement_plan only repaints), the gate
        # asks the LicenseManager, which has no license => FREE.
        displayed = Tier.MAX
        self.assertEqual(displayed, Tier.MAX)
        self.assertEqual(self.svc.entitlements.plan(), Tier.FREE)
        self.assertFalse(self.svc.entitlements.check_tool(CODE_TOOL).allowed)
        self.assertIsNotNone(self.svc.entitlements.gate(CODE_TOOL))
        self.assertEqual(self._run().error.code, ErrorCode.ENTITLEMENT_DENIED)

    def test_paid_tool_matrix_is_unchanged(self):
        cat = default_catalog()
        self.assertEqual(cat.get(CODE_TOOL).min_plan, Tier.PRO)
        self.assertEqual(cat.get("agent.run").min_plan, Tier.MAX)
        self.svc.activate(self.sb.token(Tier.PRO))
        self.assertFalse(self.svc.entitlements.check_tool("agent.run").allowed)    # PRO is not MAX


class ProductionGuardTests(Base):
    def test_production_build_rejects_dev_issuance(self):
        with self.assertRaises(DevIssuanceDisabled):
            issue_dev_license(self.sb.key_path, plan=Tier.PRO, build_channel="production",
                              public_keys_dir=self.sb.pub_dir, project_root=REPO)
        for weird in ("", "Production", "dev", None.__class__.__name__):
            with self.assertRaises(DevIssuanceDisabled, msg=weird):
                issue_dev_license(self.sb.key_path, plan=Tier.PRO, build_channel=weird,
                                  public_keys_dir=self.sb.pub_dir, project_root=REPO)

    def test_issuance_follows_the_real_build_flag_and_ignores_environment(self):
        import os
        from unittest import mock
        from jarvisai import build_flags
        env = {"JARVISAI_DEVELOPER_TOOLS": "1", "JARVISAI_BUILD_CHANNEL": "development"}
        with mock.patch.object(build_flags, "BUILD_CHANNEL", "production"), mock.patch.dict(os.environ, env):
            self.assertFalse(dev_issuer.dev_issuance_enabled())
            with self.assertRaises(DevIssuanceDisabled):
                issue_dev_license(self.sb.key_path, plan=Tier.MAX, public_keys_dir=self.sb.pub_dir,
                                  project_root=REPO)

    def test_cli_refuses_in_production(self):
        from unittest import mock
        from jarvisai import build_flags
        spec = importlib.util.spec_from_file_location("license_tool", REPO / "scripts" / "license_tool.py")
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        with mock.patch.object(build_flags, "BUILD_CHANNEL", "production"):
            self.assertEqual(tool.main(["issue-dev", "--key", str(self.sb.key_path), "--plan", "pro"]), 2)

    def test_production_keyring_drops_development_keys(self):
        token = self.sb.token(Tier.PRO)
        prod_view = KeyRing(k for k in (self.sb.keyring.get(i) for i in self.sb.keyring.kids())
                            if k is not None).production_only()
        self.assertEqual(len(prod_view), 0)
        m = self.sb.manager(prod_view)
        res = m.activate(token)
        self.assertEqual((res.ok, res.code), (False, "unknown_key"))
        self.assertEqual(m.plan(), Tier.FREE)

    def test_shipped_development_public_key_is_ignored_in_production_builds(self):
        shipped = KeyRing.from_directory(REPO / "src" / "jarvisai" / "licensing" / "public_keys")
        self.assertTrue(len(shipped) >= 1)
        self.assertTrue(all(shipped.get(k).is_test for k in shipped.kids()))      # only development keys ship
        self.assertEqual(len(default_keyring(development_build=False)), 0)
        self.assertEqual(default_keyring(development_build=True).kids(), shipped.kids())

    def test_production_key_cannot_be_used_by_the_dev_issuer(self):
        prod = Sandbox(purpose="production", kid="prod-test-1")
        self.addCleanup(prod.close)
        with self.assertRaises(DevIssuanceError):
            issue_dev_license(prod.key_path, plan=Tier.PRO, build_channel="development",
                              public_keys_dir=prod.pub_dir, project_root=REPO)

    def test_private_key_inside_project_is_refused(self):
        with self.assertRaises(DevIssuanceError):
            issue_dev_license(self.sb.key_path, plan=Tier.PRO, build_channel="development",
                              public_keys_dir=self.sb.pub_dir, project_root=self.sb.tmp)

    def test_release_check_flags_development_keys(self):
        spec = importlib.util.spec_from_file_location("bc", REPO / "scripts" / "build_channel.py")
        bc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bc)
        self.assertTrue(bc.dev_key_problems(self.sb.pub_dir))                 # development key => problem
        prod = Sandbox(purpose="production", kid="prod-test-1")
        self.addCleanup(prod.close)
        self.assertEqual(bc.dev_key_problems(prod.pub_dir), [])

    def test_free_license_cannot_be_issued(self):
        with self.assertRaises(DevIssuanceError):
            self.sb.token(Tier.FREE)

    def test_no_private_key_material_in_the_source_tree(self):
        import re
        pem = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----\s+[A-Za-z0-9+/=]{20,}")   # a real PEM body
        for f in (REPO / "src").rglob("*"):
            if f.is_file() and f.suffix not in (".pyc", ".npz"):
                self.assertIsNone(pem.search(f.read_bytes()), str(f))
        self.assertFalse(list(REPO.rglob("*.private.pem")))
        self.assertIn("*.private.pem", (REPO / ".gitignore").read_text(encoding="utf-8"))


class CompatibilityTests(Base):
    def test_production_purpose_keys_still_verify_as_real_licenses(self):
        prod = Sandbox(purpose="production", kid="prod-test-1")
        self.addCleanup(prod.close)
        from jarvisai.licensing.issuer import LicenseIssuer
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        issuer = LicenseIssuer(load_pem_private_key(prod.key_path.read_bytes(), None), "prod-test-1")
        token = issuer.issue(license_id="P-1", plan=Tier.PRO, issued_at=T0, duration_days=30)
        v = parse_and_verify(token, prod.keyring)
        self.assertFalse(v.key.is_test)
        m = prod.manager()
        self.assertTrue(m.activate(token).ok)
        self.assertFalse(m.status().is_test)
        self.assertEqual(len(default_keyring(development_build=False)), 0)     # production ring unchanged

    def test_dev_token_format_is_the_standard_schema(self):
        v = parse_and_verify(self.sb.token(Tier.MAX, license_id="DEV-MAX-X"), self.sb.keyring)
        p = v.payload
        self.assertEqual((p.typ, p.ver, p.plan, p.status, p.license_id, p.issuer),
                         ("license", 1, Tier.MAX, "active", "DEV-MAX-X", "jarvisai-dev"))
        self.assertTrue(v.key.is_test)
        self.assertIsNone(p.device_id)


if __name__ == "__main__":
    unittest.main()
