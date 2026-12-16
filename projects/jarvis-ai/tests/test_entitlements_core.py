import unittest

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import ToolResult
from jarvisai.entitlements.service import EntitlementService
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.registry import ToolRegistry
from tests.license_helpers import Env


class CoreIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.cat = default_catalog()
        self.svc = EntitlementService(self.cat, self.env.manager)

    def test_free_gate_preserves_basic_tools_and_blocks_paid_actions(self):
        reg = ToolRegistry()
        register_builtin(reg)
        for name in reg.names():
            required = self.cat.get(name).min_plan
            if required is not Tier.FREE:
                refusal = self.svc.gate(name)
                self.assertEqual(refusal.error_code, "plan_required", name)
                self.assertEqual(refusal.data["required_plan"], required.value)
            else:
                self.assertIsNone(self.svc.gate(name), name)

    def test_core_runs_a_real_command_with_gate_installed(self):
        calls = []
        reg = ToolRegistry()
        register_builtin(reg, opener=lambda url: calls.append(url) or True)
        core = JarvisCore(reg, lambda r: Channel.UI, gate=self.svc.gate)
        reply = core.handle("открой сайт example.com")
        self.assertTrue(reply.ok, reply.text if hasattr(reply, "text") else reply)

    def test_core_reports_plan_required_to_the_user(self):
        reg = ToolRegistry()
        register_builtin(reg)
        deny = lambda name: ToolResult.failure("plan_required", "нужен PRO")  # noqa: E731
        core = JarvisCore(reg, lambda r: Channel.UI, gate=deny)
        reply = core.handle("сделай громче")
        self.assertFalse(reply.ok)
        self.assertIn("тариф", str(reply.text).lower())


if __name__ == "__main__":
    unittest.main()
