import unittest

from jarvisai.core.executor import Executor
from jarvisai.core.types import PlanStep, Risk, ToolResult
from jarvisai.entitlements.plans import DEFAULT_FEATURE_MIN_PLAN, PlanConfig, PlanConfigError
from jarvisai.entitlements.service import EntitlementService
from jarvisai.licensing.model import DAY, LicenseState as S
from jarvisai.licensing.tiers import LIMITS, Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.catalog import ToolCatalog, default_catalog
from jarvisai.tools.manifest import Availability, Permission, RiskClass, ToolManifest
from jarvisai.tools.registry import Param, ToolRegistry, ToolSpec
from tests.license_helpers import Env


def _manifest(tool_id, plan, features=()):
    return ToolManifest(tool_id, tool_id, "t", (Permission.SYSTEM_READ,), plan, 5, RiskClass.LOW,
                        Availability.IMPLEMENTED, required_features=features)


class EntitlementTests(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.cat = default_catalog()
        self.svc = EntitlementService(self.cat, self.env.manager)

    def activate(self, plan, **kw):
        base = dict(license_id="L1", plan=plan, issued_at=self.env.clock.now, duration_days=30)
        base.update(kw)
        self.assertTrue(self.env.manager.activate(self.env.issuer.issue(**base)).ok)

    def test_implemented_tool_access_follows_its_minimum_plan(self):
        for m in self.cat.manifests():
            if m.availability is Availability.IMPLEMENTED:
                self.assertEqual(self.svc.check_tool(m.tool_id).allowed, m.min_plan is Tier.FREE, m.tool_id)

    def test_free_denies_pro_and_max_tools_with_required_plan(self):
        d = self.svc.check_tool("code.run_python")
        self.assertEqual((d.allowed, d.code, d.required_plan, d.current_plan), (False, "plan_required", Tier.PRO, Tier.FREE))
        self.assertIn("PRO", d.message)
        self.assertEqual(self.svc.check_tool("agent.run").required_plan, Tier.MAX)

    def test_pro_access(self):
        self.activate(Tier.PRO)
        self.assertTrue(self.svc.check_tool("code.run_python").allowed)
        self.assertTrue(self.svc.check_tool("web.fetch_page").allowed)
        d = self.svc.check_tool("agent.run")
        self.assertFalse(d.allowed)
        self.assertEqual(d.required_plan, Tier.MAX)

    def test_max_access_includes_everything(self):
        self.activate(Tier.MAX)
        for m in self.cat.manifests():
            self.assertTrue(self.svc.check_tool(m.tool_id).allowed, m.tool_id)

    def test_plans_are_nested(self):
        for m in self.cat.manifests():
            need = self.svc.tool_min_plan(m.tool_id)
            self.assertTrue(Tier.MAX.includes(need))
        for feat, need in DEFAULT_FEATURE_MIN_PLAN.items():
            self.assertTrue(Tier.MAX.includes(need), feat)

    def test_features(self):
        self.assertFalse(self.svc.has_feature("vision.ocr"))
        self.assertFalse(self.svc.has_feature("macros.basic"))
        self.activate(Tier.PRO)
        self.assertTrue(self.svc.has_feature("vision.ocr"))
        self.assertTrue(self.svc.has_feature("macros.basic"))
        self.assertFalse(self.svc.has_feature("agent.advanced"))
        self.assertEqual(self.svc.check_feature("no.such").code, "not_in_catalog")

    def test_alias_is_checked_like_its_canonical_tool(self):
        self.assertTrue(self.svc.check_tool("apps.open_app").allowed)
        self.assertEqual(self.svc.check_tool("apps.open_app").subject, "app.open")

    def test_unknown_tool_fails_closed(self):
        d = self.svc.check_tool("evil.tool")
        self.assertEqual((d.allowed, d.code), (False, "not_in_catalog"))

    def test_expiry_downgrades_access(self):
        self.activate(Tier.PRO)
        self.assertTrue(self.svc.check_tool("code.run_python").allowed)
        self.env.clock.advance(days=30)
        self.assertEqual(self.env.manager.status().state, S.GRACE_PERIOD)
        self.assertTrue(self.svc.check_tool("code.run_python").allowed)    # льготный период
        self.env.clock.advance(days=8)
        self.assertFalse(self.svc.check_tool("code.run_python").allowed)
        self.assertTrue(self.svc.check_tool("app.open").allowed)            # FREE остаётся

    def test_revocation_removes_access(self):
        self.activate(Tier.MAX)
        self.env.manager.apply_revocation(self.env.issuer.revoke("L1", self.env.clock.now))
        self.assertFalse(self.svc.check_tool("agent.run").allowed)
        self.assertTrue(self.svc.check_tool("volume.set").allowed)

    def test_offline_license_keeps_working(self):
        self.activate(Tier.PRO, recheck_after_days=3)
        self.env.clock.advance(days=10)
        self.assertEqual(self.env.manager.status().state, S.OFFLINE_VALID)
        self.assertTrue(self.svc.check_tool("code.run_python").allowed)

    def test_limits_follow_plan(self):
        self.assertEqual(self.svc.limits(), LIMITS[Tier.FREE])
        self.activate(Tier.PRO)
        self.assertEqual(self.svc.limits().llm_context, (32_000, 48_000, 64_000, 98_000))

    def test_locked_tools_and_matrix(self):
        locked = self.svc.locked_tools()
        self.assertIn("agent.run", locked)
        self.assertNotIn("app.open", locked)
        row = {r["tool_id"]: r for r in self.svc.matrix()}["code.run_python"]
        self.assertEqual((row["min_plan"], row["availability"]), ("pro", "planned"))

    def test_config_overrides_and_validation(self):
        cfg = PlanConfig.from_dict({"tools": {"web.fetch_page": "free", "apps.open_app": "pro"},
                                    "features": {"vision.ocr": "max"}}, self.cat)
        svc = EntitlementService(self.cat, self.env.manager, cfg)
        self.assertTrue(svc.check_tool("web.fetch_page").allowed)
        self.assertFalse(svc.check_tool("app.open").allowed)        # алиас → канонический ID
        self.activate(Tier.PRO)
        self.assertFalse(svc.has_feature("vision.ocr"))
        for bad in ({"tools": {"typo.tool": "pro"}}, {"tools": {"app.open": "gold"}},
                    {"features": {"nope": "pro"}}, {"other": {}}, []):
            with self.assertRaises(PlanConfigError, msg=str(bad)):
                PlanConfig.from_dict(bad, self.cat)  # type: ignore[arg-type]

    def test_required_features_are_enforced(self):
        cat = ToolCatalog([_manifest("x.run", Tier.FREE, features=("agent.advanced",))])
        svc = EntitlementService(cat, self.env.manager)
        d = svc.check_tool("x.run")
        self.assertEqual((d.allowed, d.code), (False, "feature_required"))
        self.activate(Tier.MAX)
        self.assertTrue(svc.check_tool("x.run").allowed)


class ExecutorGateTests(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.calls = []
        self.reg = ToolRegistry()
        for name in ("t.free", "t.pro", "t.uncataloged"):
            self.reg.register(ToolSpec(name, name, (Param("x", int, False, 0),), Risk.SAFE,
                                       lambda x=0, _n=name: self.calls.append(_n) or ToolResult.success("ok")))
        self.cat = ToolCatalog([_manifest("t.free", Tier.FREE), _manifest("t.pro", Tier.PRO)])
        self.svc = EntitlementService(self.cat, self.env.manager)
        self.logged = []
        self.exec = Executor(self.reg, lambda r: Channel.UI,
                             lambda step, risk, res: self.logged.append((step.tool, res.error_code)), gate=self.svc.gate)

    def run_tool(self, name, **args):
        return self.exec.run_step(PlanStep(name, args))

    def test_allowed_tool_runs(self):
        self.assertTrue(self.run_tool("t.free").ok)
        self.assertEqual(self.calls, ["t.free"])

    def test_denied_tool_never_runs_handler_and_reports_plan(self):
        res = self.run_tool("t.pro")
        self.assertFalse(res.ok)
        self.assertEqual(res.error_code, "plan_required")
        self.assertEqual(res.data["required_plan"], "pro")
        self.assertEqual(self.calls, [])
        self.assertIn(("t.pro", "plan_required"), self.logged)       # отказ попадает в журнал

    def test_denial_precedes_argument_validation(self):
        res = self.run_tool("t.pro", bogus=1)
        self.assertEqual(res.error_code, "plan_required")

    def test_uncataloged_tool_is_blocked(self):
        res = self.run_tool("t.uncataloged")
        self.assertEqual((res.ok, res.error_code), (False, "denied"))
        self.assertEqual(self.calls, [])

    def test_pro_license_unlocks_at_execution_layer(self):
        self.env.manager.activate(self.env.issuer.issue(license_id="L", plan=Tier.PRO, issued_at=self.env.clock.now,
                                                        duration_days=5))
        self.assertTrue(self.run_tool("t.pro").ok)

    def test_gate_crash_fails_closed(self):
        ex = Executor(self.reg, lambda r: Channel.UI, gate=lambda name: 1 / 0)
        res = ex.run_step(PlanStep("t.free", {}))
        self.assertEqual((res.ok, res.error_code), (False, "denied"))
        self.assertEqual(self.calls, [])

    def test_unknown_tool_still_reported_as_unknown(self):
        self.assertEqual(self.run_tool("zzz").error_code, "unknown_tool")

    def test_executor_without_gate_is_unchanged(self):
        ex = Executor(self.reg, lambda r: Channel.UI)
        self.assertTrue(ex.run_step(PlanStep("t.pro", {})).ok)


if __name__ == "__main__":
    unittest.main()
