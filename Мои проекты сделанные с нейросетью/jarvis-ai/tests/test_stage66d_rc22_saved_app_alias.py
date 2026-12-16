"""Regression for the app identity recorded in the RC21 Windows console."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu.slots import resolve_app
from jarvisai.core.types import ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.winctl.api import WindowInfo
from jarvisai.winctl.manager import WindowManager
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore


class SavedAppAliasTests(TestCase):
    def test_known_product_qualifier_can_follow_an_existing_spoken_alias(self):
        self.assertEqual(resolve_app("cloudeflare one client"), "cloudflare")
        self.assertEqual(resolve_app("хапп Proxy"), "happ")
        self.assertEqual(resolve_app("msedge.exe"), "edge")
        self.assertEqual(resolve_app("cloudeflare one client tutorial"), "cloudeflare one client tutorial")
        path = r"C:\my-folder\msedge.exe"
        self.assertEqual(resolve_app(path), path)

    def test_existing_scenario_with_typo_in_saved_preference_finishes(self):
        happ = WindowInfo(10, "Happ 2.9.1", 123, "happ.exe", foreground=True)
        proxy = WindowInfo(20, "Cloudflare One Client", 9384, "cloudflare warp.exe", foreground=True)
        browser = WindowInfo(30, "YouTube", 456, "browser.exe", foreground=True)
        active = [happ]
        native = Mock(spec=["enum_windows", "get_foreground_info"])
        native.enum_windows.side_effect = lambda: [active[0]]
        native.get_foreground_info.side_effect = lambda: active[0]
        manager = WindowManager(native, sleep=lambda _: None)
        ui = Mock()
        typed = []
        ui.element_state.return_value = ToolResult.success(exists=True)

        def invoke(element, window, control_type):
            if element == "Отключить":
                active[0] = proxy
            return ToolResult.success("invoked")

        ui.invoke.side_effect = invoke
        ui.play_youtube.return_value = ToolResult.success("playing")

        def open_browser(browser_id, _url):
            self.assertEqual(browser_id, "yandex_browser")
            active[0] = browser
            return ToolResult.success("opened")

        registry = ToolRegistry()
        register_builtin(registry, window_manager=manager, ui_automation=ui, browser_url_launcher=open_browser,
                         browser_check=lambda: active[0] == browser, keyboard_sender=lambda _: True,
                         text_sender=lambda value: typed.append(value) or True)

        def process_check(name):
            self.assertEqual(name, "cloudflare")
            return ToolResult.success(exists=True)

        spec = registry.get("workflow.check_app")
        registry._tools[spec.name] = replace(spec, handler=process_check)
        with TemporaryDirectory() as tmp:
            store = WorkflowStore(Path(tmp) / "workflows.db")
            try:
                core = JarvisCore(registry, lambda _: None)
                service = WorkflowService(store, lambda: Tier.MAX, core)
                store.remember("клаудфлэр", "app", "cloudeflare one client")
                commands = [
                    "открой Happ", "если текст CONNECTED в окне Happ есть:", "нажми Отключить", "конец",
                    "если клаудфлэр запущен:", "открой клаудфлэр", "иначе:", "запусти клаудфлэр", "конец",
                    "если текст Отключено в окне Cloudflare One Client есть:", "нажми Подключить", "подожди 2 сек.",
                    "иначе:", "пропусти", "конец", "открой YouTube в Яндексе", "найди там песня 67",
                    "запусти первое видео",
                ]
                key = service.save("", "Геймерский режим", commands, kind="scenario")
                with patch("jarvisai.tools.builtin.sys.platform", "win32"), patch(
                    "jarvisai.tools.builtin._launch_windows_app", return_value=True
                ) as launch, patch.object(service, "_delay", return_value=ToolResult.success()):
                    result = service.run(key)
                self.assertTrue(result.ok, result)
                launch.assert_not_called()
                self.assertEqual(store.history()[0]["steps"][-1]["source_line"], 18)
                self.assertEqual(store.preferences()[0]["value"], "cloudeflare one client")
            finally:
                store.close()
        self.assertEqual(typed, ["https://www.youtube.com/results?search_query=67"])
        self.assertEqual(ui.invoke.call_args.kwargs["window"], "Cloudflare One Client")
        ui.play_youtube.assert_called_once()
