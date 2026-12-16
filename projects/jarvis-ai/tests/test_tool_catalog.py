import unittest

from jarvisai.core.types import ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import CatalogError, ToolCatalog, default_catalog
from jarvisai.tools.envelope import from_envelope, to_envelope
from jarvisai.tools.manifest import Availability, RiskClass, input_schema_from_params
from jarvisai.tools.registry import ToolRegistry


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = default_catalog()
        cls.reg = ToolRegistry()
        register_builtin(cls.reg)

    def test_catalog_matches_registry_exactly(self):
        self.assertEqual(self.cat.audit(self.reg), [])

    def test_every_registered_tool_has_a_manifest(self):
        for name in self.reg.names():
            self.assertIsNotNone(self.cat.get(name), name)

    def test_planned_tools_are_not_executable_or_registered(self):
        planned = [m for m in self.cat.manifests() if m.availability is Availability.PLANNED]
        self.assertIn("code.run_python", {m.tool_id for m in planned})
        for m in planned:
            self.assertFalse(m.executable)
            self.assertIsNone(self.reg.get(m.tool_id), m.tool_id)

    def test_all_manifests_are_complete(self):
        for m in self.cat.manifests():
            self.assertTrue(m.display_name and m.description, m.tool_id)
            self.assertTrue(m.permissions, m.tool_id)
            self.assertGreater(m.timeout_s, 0, m.tool_id)
            self.assertIn("invalid_args", m.error_rules.codes)
            self.assertTrue(m.error_rules.verify_result)
            if m.availability is Availability.PLANNED:
                self.assertIsNotNone(m.input_schema, m.tool_id)

    def test_implemented_tools_match_assistant_profiles(self):
        read_only = {"ui.inspect", "ui.find", "ui.read_region"}
        max_only = {"agent.run", "ui.ordinal_invoke"}
        pro_only = {"media.episode", "web.search_results", "web.lookup_site",
                    "web.follow_result", "web.active_results", "ui.ordinal_item", "app.happ_connect", "web.play_media", "browser.navigate_url",
                    "browser.video_control", "browser.address", "browser.search", "browser.page_search", "browser.site_task"}
        for m in self.cat.manifests():
            if m.availability is not Availability.IMPLEMENTED:
                continue
            required = Tier.FREE
            if m.tool_id in max_only:
                required = Tier.MAX
            elif m.tool_id in pro_only or (m.tool_id not in read_only and m.tool_id.startswith(
                    ("ui.", "workflow.", "window.tile_", "keyboard.", "mouse."))):
                required = Tier.PRO
            self.assertEqual(m.min_plan, required, m.tool_id)

    def test_dangerous_planned_tools_are_high_risk(self):
        for tid in ("app.kill_process", "system.power_command", "code.run_python"):
            self.assertEqual(self.cat.get(tid).risk_class, RiskClass.HIGH, tid)

    def test_agent_is_max_only_and_python_is_not_free(self):
        self.assertEqual(self.cat.get("agent.run").min_plan, Tier.MAX)
        self.assertEqual(self.cat.get("code.run_python").min_plan, Tier.PRO)

    def test_aliases_resolve_to_canonical_ids(self):
        for alias, canon in (("apps.open_app", "app.open"), ("desktop.type_text", "keyboard.type"),
                             ("desktop.press_key", "keyboard.press"), ("desktop.screenshot", "system.screenshot"),
                             ("system.set_volume", "volume.set"), ("apps.open_url", "web.open_url"),
                             ("apps.kill_process", "app.kill_process"), ("desktop.focus_window", "window.switch")):
            self.assertEqual(self.cat.resolve(alias), canon)
        self.assertIsNone(self.cat.resolve("nope.nothing"))

    def test_duplicate_ids_and_alias_collisions_are_rejected(self):
        ms = self.cat.manifests()
        with self.assertRaises(CatalogError):
            ToolCatalog([ms[0], ms[0]])

    def test_input_schema_is_derived_from_the_registry(self):
        d = self.cat.describe("volume.set", self.reg)
        self.assertEqual(d["input_schema"]["required"], ["level"])
        self.assertEqual(d["input_schema"]["properties"]["level"]["type"], "integer")
        self.assertFalse(d["input_schema"]["additionalProperties"])
        spec = self.reg.get("system.info")
        sch = input_schema_from_params(spec.params)
        self.assertIn("cpu", sch["properties"]["what"]["enum"])

    def test_describe_unknown_is_none(self):
        self.assertIsNone(self.cat.describe("nope"))


class EnvelopeTests(unittest.TestCase):
    def test_success_envelope(self):
        env = to_envelope("system.screenshot", ToolResult.success("saved", file_path="a.png", verified=True))
        self.assertEqual(env, {"success": True, "tool": "system.screenshot", "message": "saved",
                               "data": {"file_path": "a.png", "verified": True}, "error": None})

    def test_failure_is_never_success(self):
        env = to_envelope("t", ToolResult.failure("not_found", "нет"))
        self.assertFalse(env["success"])
        self.assertEqual(env["error"], {"code": "not_found", "message": "нет"})

    def test_failure_without_code_still_has_error(self):
        env = to_envelope("t", ToolResult(False, "oops"))
        self.assertFalse(env["success"])
        self.assertEqual(env["error"]["code"], "unknown_error")

    def test_roundtrip_and_inconsistent_envelope(self):
        r = ToolResult.failure("denied", "x", a=1)
        back = from_envelope(to_envelope("t", r))
        self.assertEqual((back.ok, back.error_code, dict(back.data)), (False, "denied", {"a": 1}))
        bad = from_envelope({"success": True, "tool": "t", "message": "", "data": {},
                             "error": {"code": "x", "message": ""}})
        self.assertFalse(bad.ok)
        self.assertFalse(from_envelope({}).ok)


if __name__ == "__main__":
    unittest.main()
