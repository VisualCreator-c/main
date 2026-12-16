"""Regression tests for the 6.6D Happ -> YouTube macro flow (no real Windows UI)."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import Risk, ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry, ToolSpec, Param
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore


COMMANDS = [
    "открой Happ",
    "запусти Йоханнесбург",
    "открой YouTube в Яндексе и найди 67",
    "запусти первое видео",
]


class ContextualMacroTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.calls = []
        self.registry = ToolRegistry()
        register_builtin(self.registry, home=Path(tmp.name), working_directory=Path(tmp.name),
                         app_launcher=lambda name: self.calls.append(("app.open", name)) or True)
        self.registry._tools["window.list"] = ToolSpec("window.list", "test", (Param("name", (str, type(None)), False, None),),
                                                      Risk.SAFE, lambda name=None: ToolResult.success("ready", windows=[name]))
        self.registry._tools["browser.open_url"] = ToolSpec("browser.open_url", "test",
            (Param("url", str), Param("browser", str)), Risk.SAFE,
            lambda url, browser: self._record(name="url", value=(browser, url)))
        self.registry._tools["browser.navigate_url"] = ToolSpec("browser.navigate_url", "test",
            (Param("url", str), Param("browser", str)), Risk.SAFE,
            lambda url, browser: self._record(name="navigate", value=(browser, url)))
        for name, params, fn in (
            ("app.happ_connect", (Param("profile", str),), lambda profile: self._record(name="happ", value=profile)),
            ("window.switch", (Param("name", (str, type(None)), False, None),), lambda name=None: self._record(name="switch", value=name)),
            ("browser.address", (Param("text", str), Param("submit", bool, False, False)),
             lambda text, submit=False: self._record(name="address", value=(text, submit))),
            ("workflow.play_first_result", (Param("query", str), Param("browser", str, False, "yandex_browser")),
             lambda query, browser="yandex_browser": self._record(name="play", value=(query, browser))),
        ):
            self.registry._tools[name] = ToolSpec(name, "test", params, Risk.SAFE, fn)
        self.core = JarvisCore(self.registry, lambda _: Channel.UI)
        self.store = WorkflowStore(Path(tmp.name) / "workflows.db")
        self.addCleanup(self.store.close)
        self.service = WorkflowService(self.store, lambda: Tier.MAX, self.core)  # Four-line macro fits MAX.
        self.core.workflows = self.service

    def _record(self, name, value):
        self.calls.append((name, value))
        return ToolResult.success(name)

    def test_original_four_lines_compile_into_context_bound_steps(self):
        steps = [item.step for item in self.service.program(COMMANDS, "macro")]
        self.assertEqual([s.tool for s in steps], [
            "app.open", "app.happ_connect", "browser.open_url", "workflow.play_first_result"])
        self.assertEqual(steps[1].args["profile"], "Йоханнесбург")
        self.assertEqual(steps[2].args["browser"], "yandex_browser")
        self.assertEqual(steps[2].args["url"], "https://www.youtube.com/results?search_query=67")
        self.assertEqual(steps[3].args["query"], "67")

    def test_original_macro_runs_all_steps_in_order_with_stubbed_tools(self):
        ident = self.service.save("", "Видео через Happ", COMMANDS)
        result = self.service.run(ident)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.calls, [
            ("app.open", "happ"), ("happ", "Йоханнесбург"),
            ("url", ("yandex_browser", "https://www.youtube.com/results?search_query=67")),
            ("play", ("67", "yandex_browser"))])
        self.assertEqual(self.store.history()[0]["completed"], 4)

    def test_unrelated_app_names_are_not_happ_profiles(self):
        steps = [i.step for i in self.service.program(["открой Happ", "запусти VS Code"], "macro")]
        self.assertEqual([s.tool for s in steps], ["app.open", "app.open"])
        self.assertEqual(steps[1].args["name"], "vscode")

    def test_no_context_means_no_implicit_server_or_first_result(self):
        steps = [i.step for i in self.service.program(["запусти Йоханнесбург"], "macro")]
        self.assertNotEqual(steps[0].tool, "app.happ_connect")
        with self.assertRaisesRegex(ValueError, "Сначала добавь шаг поиска"):
            self.service.program(["запусти первое видео"], "macro")
        with self.assertRaisesRegex(ValueError, "Сначала добавь шаг поиска"):
            self.service.program(["открой Happ", "запусти первое видео"], "macro")

    def test_scenarios_share_sequential_context_with_macros(self):
        # Ordinary scenarios (without conditions) must compile the same source
        # commands as macros, without treating each line as a new conversation.
        macro_steps = [item.step for item in self.service.program(COMMANDS, "macro")]
        scenario_steps = [item.step for item in self.service.program(COMMANDS, "scenario")]
        self.assertEqual([(s.tool, s.args) for s in scenario_steps],
                         [(s.tool, s.args) for s in macro_steps])

    def test_scenario_context_is_reset_at_branch_boundaries(self):
        # Context from outside a branch must not silently leak into it.
        commands = ["открой YouTube в Яндексе", "найди там песню 67",
                    "если папка . существует", "запусти первое видео", "конец"]
        with self.assertRaisesRegex(ValueError, "Строка 4:.*Сначала добавь"):
            self.service.program(commands, "scenario")
        # Nor may the selected conditional branch leak context after 'конец'.
        commands = ["если папка . существует", "открой YouTube в Яндексе",
                    "найди там песню 67", "конец", "запусти первое видео"]
        with self.assertRaisesRegex(ValueError, "Строка 5:.*Сначала добавь"):
            self.service.program(commands, "scenario")

    def test_wait_does_not_erase_previous_search_context(self):
        commands = ["открой YouTube в Яндексе", "подожди 5.3 сек.",
                    "найди там песня 67", "запусти первое видео"]
        for kind in ("macro", "scenario"):
            with self.subTest(kind=kind):
                steps = [item.step.tool for item in self.service.program(commands, kind)]
                self.assertEqual(steps, ["browser.open_url", "workflow.delay",
                                         "browser.navigate_url", "workflow.play_first_result"])

    def test_scenario_else_branch_does_not_inherit_if_branch(self):
        commands = ["если папка . существует", "открой YouTube в Яндексе",
                    "найди там песню 67", "иначе:", "запусти первое видео", "конец"]
        with self.assertRaisesRegex(ValueError, "Строка 5:.*Сначала добавь"):
            self.service.program(commands, "scenario")

    def test_three_line_scenario_search_and_play_runs_with_shared_context(self):
        commands = ["открой YouTube в Яндексе", "найди там песня 67",
                    "запусти первое видео"]
        ident = self.service.save("", "Видео", commands, kind="scenario")
        result = self.service.run(ident)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([kind for kind, _ in self.calls], ["url", "navigate", "play"])

    def test_scenario_context_works_within_one_branch(self):
        commands = ["если папка . существует", "открой YouTube в Яндексе",
                    "найди там песню 67", "запусти первое видео", "конец"]
        steps = [item.step.tool for item in self.service.program(commands, "scenario")]
        self.assertEqual(steps, ["workflow.check_folder", "browser.open_url",
                                 "browser.navigate_url", "workflow.play_first_result"])

    def test_scenario_matches_six_line_user_sequence_without_service_requirement(self):
        commands = ["запусти клаудфлэр", "подожди 5.3 сек.", "нажми подключить",
                    "открой YouTube в Яндексе", "найди там песня 67",
                    "запусти первое видео"]
        steps = [item.step.tool for item in self.service.program(commands, "scenario")]
        self.assertEqual(steps, ["app.open", "workflow.delay", "ui.click", "browser.open_url",
                                 "browser.navigate_url", "workflow.play_first_result"])

    def test_first_video_tool_is_pro_only_in_real_entitlement_catalog(self):
        from jarvisai.tools.catalog import default_catalog
        from jarvisai.entitlements.service import EntitlementService
        from tests.license_helpers import Env
        env = Env()
        self.addCleanup(env.close)
        gate = EntitlementService(default_catalog(), env.manager)
        refusal = gate.gate("workflow.play_first_result")
        self.assertIsNotNone(refusal)
        self.assertEqual(refusal.error_code, "plan_required")
        self.assertEqual(refusal.data["required_plan"], "pro")

    def test_failed_profile_stops_macro_without_browser_side_effect(self):
        self.registry._tools["app.happ_connect"] = ToolSpec("app.happ_connect", "test", (Param("profile", str),),
            Risk.SAFE, lambda profile: ToolResult.failure("happ_profile_unavailable", profile))
        ident = self.service.save("", "Недоступный сервер", COMMANDS)
        result = self.service.run(ident)
        self.assertFalse(result.ok)
        self.assertIn("Йоханнесбург", result.message)
        self.assertEqual(self.calls, [("app.open", "happ")])
        self.assertEqual([r["status"] for r in self.store.history()[0]["steps"]],
                         ["success", "failed", "skipped", "skipped"])


class HappProfileAliasTests(unittest.TestCase):
    def test_city_aliases_only_match_exact_canonical_profile(self):
        from jarvisai.ui_automation.integrations import _profile_key
        self.assertEqual(_profile_key("Йоханнесбург"), _profile_key("Johannesburg"))
        self.assertEqual(_profile_key("Иоганнесбург"), _profile_key("Johannesburg"))
        self.assertNotEqual(_profile_key("Йоханнесбург 2"), _profile_key("Johannesburg"))


class YoutubeActiveBrowserTests(unittest.TestCase):
    def _tool(self, browser_process="browser.exe"):
        self.opened = []
        self.keys = []
        self.typed = []
        self.ui = SimpleNamespace(play_youtube=Mock())
        self.ui.play_youtube.side_effect = lambda query, foreground, open_watch: open_watch(
            "https://www.youtube.com/watch?v=abcdefghijk")
        windows = lambda name=None: [SimpleNamespace(foreground=True, process=browser_process, hwnd=9, pid=11)]
        manager = SimpleNamespace(list_windows=windows)
        registry = ToolRegistry()
        register_builtin(registry, ui_automation=self.ui, window_manager=manager,
                         opener=lambda url: self.opened.append(url) or True,
                         keyboard_sender=lambda keys: self.keys.append(keys) or True,
                         text_sender=lambda value: self.typed.append(value) or True,
                         browser_check=lambda: True)
        return registry.get("workflow.play_first_result").handler

    def test_uses_current_yandex_tab_not_system_default_browser(self):
        play = self._tool()
        result = play("67", "yandex_browser")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.opened, [])
        self.assertEqual(self.typed[-1], "https://www.youtube.com/watch?v=abcdefghijk")
        self.assertEqual(self.keys[-1], ["enter"])
        self.ui.play_youtube.assert_called_once()

    def test_does_not_act_on_unrelated_browser(self):
        play = self._tool("chrome.exe")
        result = play("67", "yandex_browser")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_found")
        self.assertEqual(self.opened, [])
        self.ui.play_youtube.assert_not_called()


if __name__ == "__main__":
    unittest.main()
