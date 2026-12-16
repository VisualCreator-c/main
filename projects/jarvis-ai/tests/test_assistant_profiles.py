from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from jarvisai.agent.advanced import AdvancedTasks
from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import default_nlu
from jarvisai.agent.task_phrases import Episode, matches_episode
from jarvisai.chat.generation import ChatResult
from jarvisai.core.types import ToolResult
from jarvisai.entitlements.service import EntitlementService
from jarvisai.licensing.model import LicenseState
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.registry import ToolRegistry
from jarvisai.tools.web_results import ResultsPage, WebResult
from jarvisai.ui_automation.windows import WindowsUIAutomation
from jarvisai.winctl.api import WindowInfo
from jarvisai.winctl.manager import WindowManager
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore
from tests.test_ui_automation import _Automation, _Control, _Pattern


class AssistantProfileTests(unittest.TestCase):
    def setUp(self):
        self.tier = Tier.FREE
        self.registry = ToolRegistry()
        self.confirm = Mock(return_value=Channel.UI)
        self.model = Mock()
        self.ui = Mock()
        self.launch = Mock(return_value=True)
        self.open_url = Mock(return_value=True)
        self.lookup = Mock()
        self.windows = Mock()
        self.windows.list_windows.return_value = [WindowInfo(1, "Notepad", 2, "notepad.exe")]
        self.windows.act.return_value = SimpleNamespace(
            ok=True, action="maximize", code="ok", title="Notepad")
        source = SimpleNamespace(status=lambda: SimpleNamespace(plan=self.tier, state=LicenseState.FREE))
        self.access = EntitlementService(default_catalog(), source)
        register_builtin(self.registry, app_launcher=self.launch, window_manager=self.windows,
                         ui_automation=self.ui, advanced_task=lambda goal: self.advanced.run(goal),
                         opener=self.open_url, web_lookup=self.lookup, assistant_tier=self.access.plan)
        self.core = JarvisCore(self.registry, self.confirm, gate=self.access.gate,
                               assistant_tier=self.access.plan)
        self.advanced = AdvancedTasks(
            self.registry, self.core._exec, self.core._planner, default_nlu(),
            self.confirm, self.model, lambda: "installed", self.access.gate, self.core._cancelled,
        )

    def enable_memory(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "workflows.db"
        store = WorkflowStore(path)
        self.addCleanup(store.close)
        self.core.workflows = WorkflowService(store, self.access.plan, self.core)
        return path

    def test_free_single_command_pro_chains_and_ui(self):
        self.assertTrue(self.core.handle("открой Блокнот").ok)
        self.launch.assert_called_once_with("notepad")
        self.assertFalse(self.core.handle("открой Блокнот, затем разверни Блокнот").ok)
        self.windows.act.assert_not_called()
        reply = self.core.handle("введи hello в поле Поиск в окне Блокнот")
        self.assertEqual(reply.results[0].error_code, "plan_required")
        self.ui.set_value.assert_not_called()
        self.tier = Tier.PRO
        self.ui.set_value.return_value = ToolResult.success()
        self.assertTrue(self.core.handle("введи hello в поле Поиск в окне Блокнот").ok)
        self.ui.set_value.assert_called_once_with(element="Поиск", text="hello", window="Блокнот")
        self.assertTrue(self.core.handle("открой Блокнот, затем разверни Блокнот").ok)
        self.model.chat_ex.assert_not_called()

    def test_only_max_plans_and_known_actions_skip_model(self):
        self.tier = Tier.PRO
        command = "Джарвис, выполни задачу: открой Блокнот, затем разверни его"
        reply = self.core.handle(command)
        self.assertEqual(reply.results[0].data["required_plan"], "max")
        self.confirm.assert_not_called()
        self.tier = Tier.MAX
        reply = self.core.handle(command)
        self.assertTrue(reply.ok, reply.text)
        self.assertEqual(reply.results[0].data["steps"], 2)
        self.model.chat_ex.assert_not_called()
        self.launch.assert_called_once_with("notepad")
        self.windows.list_windows.assert_called_once_with("notepad")
        self.assertIn("Открыть приложение", self.confirm.call_args.args[0].description)

    def prepare_model_click(self):
        self.tier = Tier.MAX
        self.ui.inspect.return_value = ToolResult.success(
            window="Notepad", elements=[
                {"name": "Документ", "type": "edit", "enabled": True},
                {"name": "sensitive visible text", "type": "text", "enabled": True},
            ])
        self.model.chat_ex.return_value = ChatResult(json.dumps([
            {"tool": "ui.click", "args": {"element": "File", "window": "Notepad"}},
            {"tool": "ui.find", "args": {"element": "Save As", "window": "Notepad"}},
        ]))
        self.ui.invoke.return_value = ToolResult.success()

    def test_max_uses_observed_controls_verifies_postcondition_and_stops(self):
        self.prepare_model_click()
        self.ui.find.side_effect = [ToolResult.success(), ToolResult.failure("ui_unconfirmed")]
        reply = self.core.handle("выполни задачу: помоги добраться до сохранения в окне Notepad")
        self.assertFalse(reply.ok)
        self.assertEqual(reply.results[-1].data["step"], 2)
        self.assertEqual([item.kwargs["present"] for item in self.ui.find.call_args_list], [False, True])
        self.ui.invoke.assert_called_once()
        prompt = self.model.chat_ex.call_args.args[1][0]["content"]
        self.assertIn("Документ", prompt)
        self.assertNotIn("sensitive visible text", prompt)

    def test_max_rejects_invalid_tool_and_unverifiable_click(self):
        self.prepare_model_click()
        for step in (
            {"tool": "keyboard.press", "args": {"keys": ["enter"]}},
            {"tool": "ui.click", "args": {"element": "File", "window": "Notepad"}},
            {"tool": "app.open", "args": {"name": "powershell"}},
        ):
            self.model.chat_ex.return_value = ChatResult(json.dumps([step]))
            reply = self.core.handle("выполни задачу: помоги добраться до сохранения в окне Notepad")
            self.assertEqual(reply.results[0].error_code, "agent_plan_unavailable")
        self.confirm.assert_not_called()
        self.ui.invoke.assert_not_called()

    def test_max_requires_ui_approval_and_rechecks_license_after_it(self):
        self.tier = Tier.MAX
        self.confirm.return_value = Channel.VOICE
        self.core.handle("выполни задачу: открой Блокнот")
        self.launch.assert_not_called()
        def downgrade(_request):
            self.tier = Tier.PRO
            return Channel.UI
        self.confirm.side_effect = downgrade
        reply = self.core.handle("выполни задачу: открой Блокнот")
        self.assertEqual(reply.results[0].error_code, "plan_required")
        self.launch.assert_not_called()

    def test_free_reads_corner_and_cannot_use_mouse_or_memory(self):
        self.enable_memory()
        self.ui.read_region.return_value = ToolResult.success(values=["58"], numbers=True, source="uia")
        reply = self.core.handle("Джарвис, какое число написано сверху слева?")
        self.assertTrue(reply.ok, reply.text)
        self.assertIn("58", reply.text)
        self.ui.read_region.assert_called_once_with(region="top_left", numbers=True, window="")
        reply = self.core.handle("нажми вторую кнопку")
        self.assertFalse(reply.ok)
        self.ui.ordinal_item.assert_not_called()
        self.assertFalse(self.core.handle("запомни, что я остановился на 5 серии сериала Шерлок").ok)
        self.assertEqual(self.core.workflows.store.preferences(), [])

    def test_max_direct_site_and_ordinal_results_never_open_search_page(self):
        self.tier = Tier.MAX
        self.lookup.return_value = [
            WebResult("Цифровой музей — официальный сайт", "https://museum-now.org/"),
            WebResult("Музей кино", "https://museum-film.org/"),
        ]
        for phrase in ("Открой сайт Цифровой музей", "Зайди на Цифровой музей"):
            self.assertTrue(self.core.handle(phrase).ok)
            self.open_url.assert_called_with("https://museum-now.org/")
        self.open_url.reset_mock()
        reply = self.core.handle("найди сайты по запросу музеи")
        self.assertTrue(reply.ok)
        self.lookup.assert_called_with("музеи")
        self.open_url.assert_not_called()
        self.assertTrue(self.core.handle("открой второй сайт").ok)
        self.open_url.assert_called_once_with("https://museum-film.org/")
        self.assertFalse(self.core.handle("открой десятый сайт").ok)
        self.tier = Tier.PRO
        self.assertTrue(self.core.handle("найди сайты по запросу музеи").ok)
        self.assertTrue(self.core.handle("открой второй сайт").ok)
        self.tier = Tier.FREE
        self.assertFalse(self.core.handle("открой второй сайт").ok)

    def test_ambiguous_and_missing_site_lookup_preserve_uncertainty(self):
        self.tier = Tier.MAX
        self.lookup.return_value = [
            WebResult("Маяк", "https://magazine-now.org/"),
            WebResult("Маяк", "https://movie-now.org/"),
        ]
        self.assertFalse(self.core.handle("открой сайт Маяк").ok)
        self.open_url.assert_not_called()
        self.assertTrue(self.core.handle("второй").ok)
        self.open_url.assert_called_once_with("https://movie-now.org/")
        self.lookup.side_effect = OSError("search unavailable")
        self.assertFalse(self.core.handle("открой сайт Маяк").ok)
        self.open_url.assert_called_once()

    def test_pro_explicit_episode_memory_persists_and_max_tracks_evidence(self):
        path = self.enable_memory()
        self.tier = Tier.PRO
        self.assertTrue(self.core.handle("Запомни, что я остановился на 5 серии сериала Шерлок").ok)
        store = WorkflowStore(path)
        self.addCleanup(store.close)
        self.core.workflows = WorkflowService(store, self.access.plan, self.core)
        reply = self.core.handle("На какой серии я остановился в сериале Шерлок?")
        self.assertIn("5-я серия", reply.text)
        self.assertTrue(reply.ok)
        self.tier = Tier.MAX
        self.ui.play_youtube.return_value = ToolResult.failure("episode_not_verified")
        self.windows.list_windows.return_value = [WindowInfo(1, "YouTube", 2, "chrome.exe", foreground=True)]
        self.assertFalse(self.core.handle('открой 6 серию фильма "Лучше звоните Солу"').ok)
        reply = self.core.handle("На какой серии именно этого фильма я остановился?")
        self.assertTrue(reply.ok)
        self.assertIn("6-я серия", reply.text)
        self.assertIn("не подтверждено", reply.text)
        self.ui.play_youtube.return_value = ToolResult.success("media_playing", verified=True)
        self.assertTrue(self.core.handle('открой 2 сезон 5 серию фильма "Друзья"').ok)
        reply = self.core.handle("На какой серии я остановился в сериале Друзья?")
        self.assertIn("сезон 2, 5-я серия", reply.text)
        self.assertIn("подтвердить", reply.text)
        self.tier = Tier.FREE
        self.assertFalse(self.core.handle("на какой серии я остановился в сериале Друзья").ok)

    def test_max_plans_next_phase_using_new_window_observation(self):
        self.tier = Tier.MAX
        rows = [{"name": "Режим проекта", "type": "button", "enabled": True}]
        self.ui.inspect.side_effect = [
            ToolResult.success(window="Notepad", elements=[]),
            ToolResult.success(window="Notepad", elements=rows),
        ]
        self.model.chat_ex.side_effect = [
            ChatResult(json.dumps({"steps": [{"tool": "ui.inspect", "args": {"window": "Notepad"}}],
                                   "continue": True})),
            ChatResult(json.dumps({"steps": [
                {"tool": "ui.click", "args": {"element": "Режим проекта", "window": "Notepad"}},
                {"tool": "ui.find", "args": {"element": "Проект готов", "window": "Notepad"}}],
                "continue": False}, ensure_ascii=False)),
        ]
        self.ui.invoke.return_value = ToolResult.success()
        self.ui.find.return_value = ToolResult.success()
        reply = self.core.handle("Подготовь рабочее место для проекта в окне Notepad")
        self.assertTrue(reply.ok, reply.text)
        self.assertEqual(reply.results[0].data["steps"], 3)
        self.assertEqual(self.confirm.call_count, 2)
        prompt = self.model.chat_ex.call_args.args[1][0]["content"]
        self.assertIn("Режим проекта", prompt)
        self.ui.invoke.assert_called_once()


class VerifiedUITests(unittest.TestCase):
    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_corner_read_filters_by_position_and_control_type(self):
        target = _Control("58", "Text")
        target.BoundingRectangle = SimpleNamespace(left=15, top=38, right=52, bottom=64)
        other = _Control("17", "Text")
        other.BoundingRectangle = SimpleNamespace(left=900, top=800, right=950, bottom=840)
        edit = _Control("123", "Edit")
        edit.BoundingRectangle = target.BoundingRectangle
        window = _Control("Example", "Window", [target, other, edit])
        window.NativeWindowHandle = 111
        window.BoundingRectangle = SimpleNamespace(left=0, top=0, right=1000, bottom=1000)
        result = WindowsUIAutomation(_Automation(window)).read_region("top_left", numbers=True)
        self.assertTrue(result.ok)
        self.assertEqual(result.data["values"], ["58"])

    def test_episode_matches_number_and_title_but_not_preview(self):
        episode = Episode("Sherlock", 5, 2)
        self.assertTrue(matches_episode("Sherlock - Season 2 Episode 5", episode))
        self.assertFalse(matches_episode("Sherlock - Season 2 Episode 5 Trailer", episode))
        self.assertFalse(matches_episode("Sherlock - Season 2 Episode 6", episode))

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_numbered_controls_bind_exact_element_and_detect_layout_change(self):
        events = []
        first = _Control("OK", "Button", pattern=_Pattern(lambda _: events.append("first")), auto_id="a")
        second = _Control("OK", "Button", pattern=_Pattern(lambda _: events.append("second")), auto_id="b")
        first.BoundingRectangle = SimpleNamespace(left=20, top=100, right=70, bottom=130)
        second.BoundingRectangle = SimpleNamespace(left=100, top=100, right=170, bottom=130)
        window = _Control("Example", "Window", [second, first])
        window.NativeWindowHandle = 111
        automation = _Automation(window)
        automation.ControlFromHandle = lambda hwnd: window if hwnd == 111 else None
        backend = WindowsUIAutomation(automation)
        observed = backend.ordinal_item(2, "button")
        self.assertTrue(observed.ok)
        args = {"index": 2, "control_type": "button", "window": "",
                **{key: observed.data[key] for key in ("identity", "name", "handle")}}
        self.assertTrue(backend.ordinal_invoke(**args).ok)
        self.assertEqual(events, ["second"])
        second.BoundingRectangle.left = 10
        self.assertEqual(backend.ordinal_invoke(**args).error_code, "ordinal_unconfirmed")
        self.assertEqual(events, ["second"])

    def test_search_extracts_public_destinations_in_provider_order(self):
        parser = ResultsPage()
        parser.feed(
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fone.org%2F">One</a>'
            '<a class="result__a" href="http://127.0.0.1/">Local</a>'
            '<a class="result__a result__a--ad" href="https://ads.org/">Ad</a>'
            '<a class="result__a" href="https://two.org/">Two</a>'
        )
        self.assertEqual([row.host for row in parser.results], ["one.org", "two.org"])
    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_unconfirmed_value_and_targeted_verification(self):
        pattern = _Pattern()
        pattern.SetValue = Mock()
        field = _Control("Search", "Edit", pattern=pattern)
        root = _Control("Notepad", "Window", [field])
        backend = WindowsUIAutomation(_Automation(root))
        self.assertTrue(backend.find("Search", window="Блокнот").ok)
        self.assertTrue(backend.find("Not here", window="Notepad", present=False).ok)
        with patch("jarvisai.ui_automation.windows._observed", side_effect=lambda probe, _time: probe()):
            result = backend.set_value("Search", "sample", "Notepad")
        self.assertEqual(result.error_code, "ui_unconfirmed")

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_named_focus_and_scroll_are_observed(self):
        field = _Control("Search", "Edit")
        field.IsKeyboardFocusable = True
        field.SetFocus = lambda: setattr(field, "HasKeyboardFocus", True)
        pattern = SimpleNamespace(VerticalScrollPercent=0)
        pattern.Scroll = Mock(side_effect=lambda h, v: setattr(pattern, "VerticalScrollPercent", 20))
        pane = _Control("Results", "Pane")
        pane.GetScrollPattern = lambda: pattern
        backend = WindowsUIAutomation(_Automation(_Control("Notepad", "Window", [field, pane])))
        self.assertTrue(backend.focus("Search", "Notepad").ok)
        self.assertTrue(backend.scroll("Results", "down", "Notepad").ok)
        pattern.Scroll.assert_called_once_with(2, 4)

    def test_tiling_is_verified_using_the_target_handle(self):
        win = WindowInfo(1, "Notepad", 2, "notepad.exe")
        api = Mock()
        api.enum_windows.return_value = [win]
        api.get_info.return_value = replace(win, maximized=False)
        api.tile.return_value = (100, 0, 200, 100)
        api.bounds.return_value = (100, 0, 200, 100)
        manager = WindowManager(api, sleep=lambda _: None)
        self.assertTrue(manager.act("tile_right", "Notepad").ok)
        api.tile.assert_called_once_with(1, True)
        api.bounds.return_value = (100, 0, 190, 90)
        self.assertEqual(manager.act("tile_right", "Notepad").code, "no_effect")
