from __future__ import annotations

import queue
import sys
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import default_nlu
from jarvisai.agent.runner import CoreRunner
from jarvisai.agent.planner import Planner
from jarvisai.core.types import Risk, ToolResult
from jarvisai.security.policy import Channel
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.ui.assistant_api import JarvisUIBridge
from jarvisai.ui_automation.windows import WindowsUIAutomation


class _Pattern:
    def __init__(self, action=None, state=0):
        self.action = action
        self.ToggleState = state
        self.Value = None
        self.IsSelected = False

    def Invoke(self):
        if self.action:
            self.action("invoke")

    def SetValue(self, value):
        self.Value = value
        if self.action:
            self.action(("set", value))

    def Select(self):
        self.IsSelected = True
        if self.action:
            self.action("select")

    def Toggle(self):
        self.ToggleState = 0 if self.ToggleState else 1
        if self.action:
            self.action(("toggle", self.ToggleState))

    def Expand(self):
        self.ExpandCollapseState = 1
        if self.action:
            self.action("expand")

    def Collapse(self):
        self.ExpandCollapseState = 0
        if self.action:
            self.action("collapse")


class _Control:
    def __init__(self, name, kind, children=None, *, auto_id="", enabled=True, pattern=None):
        self.Name = name
        self.ControlTypeName = kind + "Control"
        self.AutomationId = auto_id
        self.ClassName = "Fake" + kind
        self.IsEnabled = enabled
        self.IsOffscreen = False
        self.ProcessId = 101
        self._children = list(children or [])
        self._pattern = pattern
        self.Value = "sensitive-value-must-not-be-read"

    def GetChildren(self):
        return list(self._children)

    def GetInvokePattern(self):
        return self._pattern if self.ControlTypeName.startswith("Button") else None

    def GetValuePattern(self):
        return self._pattern if self.ControlTypeName.startswith("Edit") else None

    def GetSelectionItemPattern(self):
        return self._pattern

    def GetTogglePattern(self):
        return self._pattern

    def GetExpandCollapsePattern(self):
        return self._pattern


class _Automation:
    def __init__(self, foreground):
        self.foreground = foreground
        self.root = _Control("Desktop", "Pane", [foreground])
        self.initialized_threads = set()

    @contextmanager
    def UIAutomationInitializerInThread(self):
        thread_id = threading.get_ident()
        self.initialized_threads.add(thread_id)
        try:
            yield self
        finally:
            self.initialized_threads.discard(thread_id)

    def _require_initialized(self):
        if threading.get_ident() not in self.initialized_threads:
            raise RuntimeError("UI Automation thread was not initialized")

    def GetForegroundControl(self):
        self._require_initialized()
        return self.foreground

    def GetRootControl(self):
        self._require_initialized()
        return self.root


class UIAutomationTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.save = _Control("Save", "Button", pattern=_Pattern(self.events.append))
        self.search = _Control("Search", "Edit", pattern=_Pattern(self.events.append))
        self.option = _Control("1080p", "ListItem", pattern=_Pattern(self.events.append))
        self.resolution = _Control("Resolution", "ComboBox", [self.option])
        self.dark = _Control("Dark mode", "CheckBox", pattern=_Pattern(self.events.append, state=0))
        self.menu = _Control("File", "MenuItem", pattern=_Pattern(self.events.append))
        self.menu._pattern.ExpandCollapseState = 0
        self.window = _Control("Example App", "Window", [self.save, self.search, self.resolution, self.dark, self.menu])
        self.backend = WindowsUIAutomation(_Automation(self.window))

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_inspect_lists_controls_without_reading_field_values(self):
        result = self.backend.inspect()
        self.assertTrue(result.ok, result.message)
        names = [item["name"] for item in result.data["elements"]]
        self.assertEqual(names, ["Save", "Search", "Resolution", "1080p", "Dark mode", "File"])
        self.assertNotIn("sensitive-value-must-not-be-read", repr(result.data))

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_invoke_button_by_accessible_name(self):
        result = self.backend.invoke("Save", control_type="button")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.events, ["invoke"])

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_russian_settings_alias_can_match_a_tab_or_button_without_forcing_type(self):
        settings = _Control("Settings", "TabItem", pattern=_Pattern(self.events.append))
        self.window._children.append(settings)
        result = self.backend.invoke("настройки")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.events, ["select"])

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_invoke_prefers_actionable_parent_for_nested_text_label(self):
        events = []

        class ParentButton(_Control):
            def GetParentControl(self): return None

        class Label(_Control):
            def __init__(self, parent):
                super().__init__("Settings", "Text")
                self.parent = parent
            def GetParentControl(self): return self.parent

        button = ParentButton("", "Button", pattern=_Pattern(events.append))
        label = Label(button)
        button._children.append(label)
        self.window._children.append(button)
        result = self.backend.invoke("настройки")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(events, ["invoke"])

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_set_value_uses_value_pattern(self):
        result = self.backend.set_value("Search", "local UI automation")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(self.search._pattern.Value, "local UI automation")

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_select_and_toggle_use_accessibility_patterns(self):
        selected = self.backend.select("Resolution", "1080p")
        toggled = self.backend.toggle("Dark mode", "on")
        self.assertTrue(selected.ok, selected.message)
        self.assertTrue(toggled.ok, toggled.message)
        self.assertIn("select", self.events)
        self.assertIn(("toggle", 1), self.events)

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_expand_menu_uses_expand_collapse_pattern(self):
        result = self.backend.expand("File", True)
        self.assertTrue(result.ok, result.message)
        self.assertIn("expand", self.events)

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_uia_is_initialized_on_the_core_worker_thread(self):
        result_holder = []
        worker = threading.Thread(target=lambda: result_holder.append(self.backend.inspect()))
        worker.start()
        worker.join(timeout=2.0)
        self.assertFalse(worker.is_alive())
        self.assertTrue(result_holder[0].ok, result_holder[0].message)
        # The context is entered on the actual worker thread and released after
        # the operation; no COM/UIA Control escapes to another thread.
        self.assertEqual(self.backend._automation.initialized_threads, set())

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_empty_tree_is_not_reported_as_success_when_enumeration_failed(self):
        class BrokenWindow(_Control):
            def GetChildren(self):
                raise OSError("UIA enumeration failed")

        broken = BrokenWindow("Broken App", "Window")
        backend = WindowsUIAutomation(_Automation(broken))
        result = backend.inspect()
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "ui_tree_read_failed")
        self.assertIn("UIA enumeration failed", result.message)

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_ambiguous_element_is_rejected(self):
        duplicate = _Control("Save", "Button", pattern=_Pattern())
        self.window._children.append(duplicate)
        result = self.backend.invoke("Save", control_type="button")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_found")
        self.assertIn("неоднозначен", result.message)

    def test_backend_reports_windows_requirement_on_other_platforms(self):
        with patch("jarvisai.ui_automation.windows.sys.platform", "linux"):
            result = self.backend.inspect()
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "ui_automation_error")


class UIIntentAndRegistryTests(unittest.TestCase):
    def test_russian_and_english_interface_commands_are_deterministic(self):
        cases = {
            "посмотри интерфейс": ("ui.inspect", {}),
            "что в этом окне": ("ui.inspect", {}),
            "посмотри интерфейс Discord": ("ui.inspect", {"window": "Discord"}),
            "что находится в окне Discord": ("ui.inspect", {"window": "Discord"}),
            "show interface Notepad": ("ui.inspect", {"window": "Notepad"}),
            "нажми кнопку Сохранить": ("ui.click", {"element": "Сохранить", "control_type": "button"}),
            "нажми на настройки": ("ui.click", {"element": "настройки", "control_type": ""}),
            "нажми настройки": ("ui.click", {"element": "настройки", "control_type": ""}),
            "нажми на настройки": ("ui.click", {"element": "настройки", "control_type": ""}),
            "нажми настройки": ("ui.click", {"element": "настройки", "control_type": ""}),
            "нажми кнопку Сохранить в приложении Discord": ("ui.click", {"element": "Сохранить", "control_type": "button", "window": "Discord"}),
            "нажми на настройки в Discord": ("ui.click", {"element": "настройки", "control_type": "", "window": "Discord"}),
            "click button Save": ("ui.click", {"element": "Save", "control_type": "button"}),
            "введи запрос в поле Search": ("ui.set_value", {"element": "Search", "text": "запрос"}),
            "выбери 1080p в списке Resolution": ("ui.select", {"element": "Resolution", "value": "1080p"}),
            "включи переключатель Dark mode": ("ui.toggle", {"element": "Dark mode", "state": "on"}),
            "раскрой меню Файл": ("ui.expand", {"element": "Файл", "expanded": True}),
            "сверни список Настройки": ("ui.expand", {"element": "Настройки", "expanded": False}),
            "включи голосовое управление JarvisAI": ("jarvis.ui.voice", {"enabled": True}),
            "отключи микрофон Jarvis": ("jarvis.ui.voice", {"enabled": False}),
            "disable Jarvis voice": ("jarvis.ui.voice", {"enabled": False}),
            "открой настройки Jarvis": ("jarvis.ui.navigate", {"page": "settings"}),
            "открой в JarvisAI настройки": ("jarvis.ui.navigate", {"page": "settings"}),
            "открой вкладку Общение с ИИ": ("jarvis.ui.navigate", {"page": "chat"}),
            "открой чат Jarvis": ("jarvis.ui.navigate", {"page": "jarvis"}),
            "открой команды Jarvis": ("jarvis.ui.navigate", {"page": "jarvis"}),
            "open Jarvis chat": ("jarvis.ui.navigate", {"page": "jarvis"}),
            "open chat Jarvis": ("jarvis.ui.navigate", {"page": "jarvis"}),
            "открой ИИ-чат": ("jarvis.ui.navigate", {"page": "chat"}),
            "перейди в главную JarvisAI": ("jarvis.ui.navigate", {"page": "home"}),
            "сверни JarvisAI": ("jarvis.ui.window", {"action": "minimize"}),
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                self.assertEqual(intent.name, expected[0])
                for key, value in expected[1].items():
                    self.assertEqual(intent.slots.get(key), value)

    def test_ui_tools_are_registered_and_destructive_buttons_require_confirmation(self):
        class Backend:
            def inspect(self, **kwargs): return ToolResult.success("inspected", elements=[])
            def invoke(self, **kwargs): return ToolResult.success("invoked", element=kwargs["element"])
            def set_value(self, **kwargs): return ToolResult.success("set")
            def select(self, **kwargs): return ToolResult.success("selected")
            def toggle(self, **kwargs): return ToolResult.success("toggled")

        calls = []
        registry = ToolRegistry()
        register_builtin(registry, ui_automation=Backend(),
                         jarvis_ui=lambda action, target: calls.append((action, target)) or ToolResult.success(action, page=target))
        for name in ("ui.inspect", "ui.click", "ui.set_value", "ui.select", "ui.toggle", "ui.expand",
                     "jarvis.ui.navigate", "jarvis.ui.window", "jarvis.ui.voice"):
            self.assertIsNotNone(registry.get(name), name)
        spec = registry.get("ui.click")
        self.assertEqual(spec.effective_risk({"element": "Save"}), Risk.SAFE)
        self.assertEqual(spec.effective_risk({"element": "Delete account"}), Risk.CONFIRM)
        plan = Planner(registry).plan(default_nlu().parse("открой настройки Jarvis")[0])
        self.assertEqual(plan.steps[0].tool, "jarvis.ui.navigate")
        plan_expand = Planner(registry).plan(default_nlu().parse("раскрой меню Файл")[0])
        self.assertEqual(plan_expand.steps[0].tool, "ui.expand")
        result = registry.get("jarvis.ui.navigate").handler(page="settings")
        self.assertTrue(result.ok)
        self.assertEqual(calls, [("navigate", "settings")])
        voice = registry.get("jarvis.ui.voice").handler(enabled=True)
        self.assertTrue(voice.ok)
        self.assertEqual(calls[-1], ("voice", "on"))


class UICommandCoreIntegrationTests(unittest.TestCase):
    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def test_examples_reach_uia_backend_from_core_runner_thread(self):
        events = []
        controls = [
            _Control("Save", "Button", pattern=_Pattern(events.append)),
            _Control("Search", "Edit", pattern=_Pattern(events.append)),
        ]
        discord = _Control("Discord", "Window", controls)
        backend = WindowsUIAutomation(_Automation(discord))
        registry = ToolRegistry()
        register_builtin(registry, ui_automation=backend)
        core = JarvisCore(registry, lambda _request: Channel.BUTTON, nlu=default_nlu())
        runner = CoreRunner(core, lambda fn: fn())
        replies = []
        done = threading.Event()

        def submit_and_wait(phrase):
            event = threading.Event()
            holder = []
            runner.submit(phrase, lambda reply: (holder.append(reply), event.set()))
            self.assertTrue(event.wait(3.0), f"timed out: {phrase}")
            replies.append(holder[0])
            self.assertTrue(holder[0].ok, f"{phrase}: {holder[0].text}; {holder[0].results}")
            self.assertTrue(holder[0].results[-1].ok, f"{phrase}: {holder[0].results[-1]}")

        try:
            submit_and_wait("Посмотри интерфейс")
            submit_and_wait("Посмотри интерфейс Discord")
            submit_and_wait("Нажми кнопку Save")
        finally:
            runner.shutdown()
        self.assertIn("invoke", events)
        self.assertEqual([reply.intents[0].name for reply in replies],
                         ["ui.inspect", "ui.inspect", "ui.click"])


class JarvisUIBridgeTests(unittest.TestCase):
    def test_worker_call_is_dispatched_to_ui_thread(self):
        queue_ = queue.Queue()
        ui_thread = threading.get_ident()

        class Window:
            def assistant_action(self, action, target):
                self.called_on = threading.get_ident()
                return ToolResult.success("done", action=action, target=target)

        window = Window()
        bridge = JarvisUIBridge(window, queue_.put, timeout=2.0)
        result_holder = []
        worker = threading.Thread(target=lambda: result_holder.append(bridge("navigate", "settings")))
        worker.start()
        callback = queue_.get(timeout=1.0)
        callback()  # emulate execution by Qt main-thread poster
        worker.join(timeout=1.0)
        self.assertFalse(worker.is_alive())
        self.assertTrue(result_holder[0].ok)
        self.assertEqual(window.called_on, ui_thread)
        self.assertEqual(result_holder[0].data["target"], "settings")

    def test_bridge_timeout_is_reported(self):
        bridge = JarvisUIBridge(object(), lambda _fn: None, timeout=0.5)
        result = bridge("navigate", "chat") if threading.current_thread() is not threading.main_thread() else None
        # Main thread dispatch is deliberately direct; exercise the wait path from a worker.
        if result is None:
            holder = []
            worker = threading.Thread(target=lambda: holder.append(bridge("navigate", "chat")))
            worker.start()
            worker.join(timeout=1.0)
            self.assertEqual(holder[0].error_code, "ui_timeout")


class JarvisInternalUiTests(unittest.TestCase):
    def test_voice_api_updates_settings_checkbox_and_controller(self):
        from types import SimpleNamespace
        from jarvisai.ui.main_window import MainWindow

        class SettingsPage:
            def __init__(self):
                self.values = []
            def set_voice_enabled(self, enabled):
                self.values.append(enabled)

        class WindowStub:
            def __init__(self):
                self._settings = SimpleNamespace(general=SimpleNamespace(voice_control_enabled=False))
                self.settings_page = SettingsPage()
                self.voice = object()
                self.changes = 0
            def _on_settings_changed(self):
                self.changes += 1

        window = WindowStub()
        result = MainWindow.assistant_action(window, "voice", "on")
        self.assertTrue(result.ok, result.message)
        self.assertTrue(window._settings.general.voice_control_enabled)
        self.assertEqual(window.settings_page.values, [True])
        self.assertEqual(window.changes, 1)

    def test_unknown_internal_action_is_not_executed(self):
        from jarvisai.ui.main_window import MainWindow
        class WindowStub:
            pass
        result = MainWindow.assistant_action(WindowStub(), "execute_shell", "whoami")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_supported")


if __name__ == "__main__":
    unittest.main()
