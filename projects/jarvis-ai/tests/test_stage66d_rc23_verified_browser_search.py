"""Verify the search page before marking the workflow search as completed."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.ui_automation.integrations import play_youtube, wait_for_browser_url
from jarvisai.winctl.api import WindowInfo
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore
from tests.test_happ_and_media import _Control, _UI

SEARCH = "https://www.youtube.com/results?search_query=67"
HOME = "https://www.youtube.com/"
WATCH = "https://www.youtube.com/watch?v=abcdefghijk"


class VerifiedNavigationTests(TestCase):
    def setUp(self):
        wait = patch("jarvisai.ui_automation.integrations._wait", side_effect=lambda probe, _: probe())
        wait.start()
        self.addCleanup(wait.stop)
        self.address = _Control("Edit", "Адресная и поисковая строка", value=HOME)
        self.field = _Control("Edit", "Введите запрос")
        self.field.SetFocus = lambda: setattr(self.field, "HasKeyboardFocus", True)
        self.button = _Control("Button", "Поиск")
        self.document = _Control("Document", value=HOME, children=[self.field, self.button])
        self.ui = _UI(_Control("Window", children=[self.address, self.document]))
        self.active = WindowInfo(8, "YouTube", 9, "browser.exe", foreground=True)
        self.direct = Mock(return_value=ToolResult.success("browser_launch_requested"))
        self.entries = []

    def page(self, url):
        self.address.value = self.document.value = url

    def registry(self, *, enter=None, text_ignored=False):
        def keys(keys):
            self.assertTrue(self.field.HasKeyboardFocus, keys)
            if keys == ["enter"] and enter is not None:
                enter()
            return True

        def text(value):
            self.entries.append(value)
            self.assertTrue(self.field.HasKeyboardFocus)
            if not text_ignored:
                self.field.value = value
            return True

        registry = ToolRegistry()
        register_builtin(registry, window_manager=SimpleNamespace(list_windows=lambda: [self.active]),
                         ui_automation=self.ui, browser_check=lambda: True,
                         browser_url_launcher=self.direct, keyboard_sender=keys, text_sender=text)
        return registry

    def test_ignored_enter_uses_search_button_in_same_tab(self):
        self.button.action = Mock(side_effect=lambda: self.page(SEARCH))
        result = self.registry().get("browser.navigate_url").handler(SEARCH, "yandex_browser")
        self.assertTrue(result.ok, result)
        self.assertEqual(self.entries, ["67"])
        self.assertTrue(result.data["verified"])
        self.button.action.assert_called_once()
        self.direct.assert_not_called()

    def test_sending_keys_does_not_prove_search_or_launch_a_second_tab(self):
        result = self.registry().get("browser.navigate_url").handler(SEARCH, "yandex_browser")
        self.assertEqual(result.error_code, "browser_navigation_unconfirmed")
        self.direct.assert_not_called()

    def test_ignored_text_is_not_submitted(self):
        submit = Mock()
        self.button.action = submit
        result = self.registry(enter=submit, text_ignored=True).get("browser.navigate_url").handler(
            SEARCH, "yandex_browser")
        self.assertEqual(result.error_code, "browser_navigation_unconfirmed")
        submit.assert_not_called()
        self.direct.assert_not_called()

    def test_unicode_query_is_read_back_from_combobox(self):
        query = "Песня Земфиры"
        from urllib.parse import quote_plus
        url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
        self.field.ControlTypeName = "ComboBoxControl"
        result = self.registry(enter=lambda: self.page(url)).get("browser.navigate_url").handler(
            url, "yandex_browser")
        self.assertTrue(result.ok, result)
        self.assertEqual(self.entries, [query])
        self.direct.assert_not_called()

    def test_search_submitted_with_enter_does_not_click_button(self):
        self.button.action = Mock()
        result = self.registry(enter=lambda: self.page(SEARCH)).get("browser.navigate_url").handler(
            SEARCH, "yandex_browser")
        self.assertTrue(result.ok, result)
        self.button.action.assert_not_called()
        self.direct.assert_not_called()

    def test_changed_window_prevents_fallback(self):
        self.button.action = Mock()
        def lose_focus():
            self.active = replace(self.active, hwnd=11)
        result = self.registry(enter=lose_focus).get("browser.navigate_url").handler(SEARCH, "yandex_browser")
        self.assertEqual(result.error_code, "focus_denied")
        self.button.action.assert_not_called()
        self.direct.assert_not_called()

    def test_changed_tab_in_same_window_prevents_fallback(self):
        self.button.action = Mock()
        tabs = [_Control("TabItem"), _Control("TabItem")]
        for index, tab in enumerate(tabs):
            tab.GetRuntimeId = lambda index=index: (1, index)
            tab.GetSelectionItemPattern = lambda tab=tab: tab
        tabs[0].IsSelected = True
        self.ui.root.children[:0] = tabs

        def switch_tabs():
            tabs[0].IsSelected = False
            tabs[1].IsSelected = True
            self.page(SEARCH)

        result = self.registry(enter=switch_tabs).get("browser.navigate_url").handler(SEARCH, "yandex_browser")
        self.assertEqual(result.error_code, "focus_denied")
        self.button.action.assert_not_called()
        self.direct.assert_not_called()

    def test_unsubmitted_address_is_not_a_loaded_page(self):
        self.address.value = SEARCH
        self.address.HasKeyboardFocus = True
        self.assertFalse(wait_for_browser_url(self.ui, SEARCH, lambda: (8, 9), 0).ok)

    def test_address_cannot_override_a_different_committed_document_url(self):
        self.address.value = SEARCH
        self.assertFalse(wait_for_browser_url(self.ui, SEARCH, lambda: (8, 9), 0).ok)
        self.document.value = ""
        self.assertTrue(wait_for_browser_url(self.ui, SEARCH, lambda: (8, 9), 0).ok)

    def test_correct_query_and_not_merely_same_results_path(self):
        self.page(SEARCH.replace("67", "66"))
        result = wait_for_browser_url(self.ui, SEARCH, lambda: (8, 9), 0)
        self.assertFalse(result.ok)
        self.page(SEARCH + "&sp=1")
        self.assertTrue(wait_for_browser_url(self.ui, SEARCH, lambda: (8, 9), 0).ok)

    def test_search_field_inside_document_cannot_masquerade_as_browser_address(self):
        self.document.children = [_Control("Edit", "Address bar", value=SEARCH)]
        self.assertFalse(wait_for_browser_url(self.ui, SEARCH, lambda: (8, 9), 0).ok)

    def test_title_link_without_url_requires_confirmed_youtube_watch_page(self):
        self.page(SEARCH)
        first = _Control("Hyperlink", "Песня 67")
        first.AutomationId = "video-title"

        def activate():
            self.page(WATCH)
            self.document.children = [_Control("Button", "Pause")]

        first.action = Mock(side_effect=activate)
        self.document.children = [first, _Control("Hyperlink", "Other video",
                                                   value=WATCH.replace("abc", "ABC"))]
        result = play_youtube(self.ui, "67", lambda: (8, 9), self.direct)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.data["url"], WATCH)
        first.action.assert_called_once()
        self.direct.assert_not_called()

    def test_first_heading_link_without_url_opens_after_noop_invoke(self):
        self.page(SEARCH)
        other = _Control("Hyperlink", "Название канала", action=Mock(), value="/@user")
        first = _Control("Hyperlink", "Песня 67", action=Mock())
        heading = _Control("Group", "Песня 67", children=[first])
        heading.AriaRole = "heading"
        main = _Control("Group", children=[other, heading])
        main.AriaRole = "main"
        self.document.children = [
            _Control("Hyperlink", "Посторонняя ссылка", value=WATCH.replace("abc", "DEF"), action=Mock()),
            main,
        ]

        def click():
            self.page(WATCH)
            self.document.children = [_Control("Button", "Pause")]

        first.Click = Mock(side_effect=click)
        result = play_youtube(self.ui, "67", lambda: (8, 9), self.direct)
        self.assertTrue(result.ok, result)
        self.assertEqual(result.data["url"], WATCH)
        first.action.assert_called_once()
        first.Click.assert_called_once()
        other.action.assert_not_called()
        self.direct.assert_not_called()

    def test_scenario_opens_one_tab_and_plays_first_heading_without_url(self):
        first = _Control("Hyperlink", "Песня 67")
        heading = _Control("Heading", "Песня 67", children=[first])
        other = _Control("Hyperlink", "Другой ролик", value=WATCH.replace("abc", "DEF"), action=Mock())

        def activate():
            self.page(WATCH)
            self.document.children = [_Control("Button", "Pause")]

        def show_results():
            self.page(SEARCH)
            self.document.children = [heading, other]

        first.action = Mock(side_effect=activate)
        self.button.action = Mock(side_effect=show_results)
        registry = self.registry()
        with TemporaryDirectory() as tmp:
            store = WorkflowStore(Path(tmp) / "workflows.db")
            try:
                core = JarvisCore(registry, lambda _: None)
                service = WorkflowService(store, lambda: Tier.MAX, core)
                key = service.save("", "Геймерский режим", [
                    "открой YouTube в Яндексе", "найди там песня 67", "запусти первое видео",
                ], kind="scenario")
                result = service.run(key)
                self.assertTrue(result.ok, result)
            finally:
                store.close()
        self.direct.assert_called_once_with("yandex_browser", HOME.rstrip("/"))
        self.assertEqual(self.entries, ["67"])
        first.action.assert_called_once()
        other.action.assert_not_called()

    def test_stale_invoke_on_replaced_result_rechecks_before_clicking(self):
        for navigated in (True, False):
            with self.subTest(navigated=navigated):
                self.page(SEARCH)
                old = _Control("Hyperlink", "Song")
                fresh = _Control("Hyperlink", "Song")
                old.AutomationId = fresh.AutomationId = "video-title"
                self.document.children = [old]

                def watch():
                    self.page(WATCH)
                    self.document.children = [_Control("Button", "Pause")]

                def stale():
                    if navigated:
                        watch()
                    else:
                        self.document.children = [fresh]
                    raise OSError(-2147220991, "stale")

                old.action = stale
                fresh.Click = Mock(side_effect=watch)
                result = play_youtube(self.ui, "67", lambda: (8, 9), self.direct)
                self.assertTrue(result.ok, result)
                self.assertEqual(fresh.Click.call_count, int(not navigated))
                self.direct.assert_not_called()
