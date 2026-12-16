"""User-facing PRO browsing on unrelated sites, with observed tab state."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import default_nlu
from jarvisai.core.types import ToolResult
from jarvisai.entitlements.service import EntitlementService
from jarvisai.licensing.model import LicenseState
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.registry import ToolRegistry
from jarvisai.ui_automation.browser_page import control_media, enter_search
from jarvisai.ui_automation.integrations import wait_for_browser_url
from jarvisai.ui_automation.windows import WindowsUIAutomation
from jarvisai.web_address import browser_url
from jarvisai.winctl.api import WindowInfo
from tests.test_site_task import Node
from tests.test_ui_automation import _Automation


class BrowserLanguageTests(unittest.TestCase):
    def test_search_and_browser_media_are_separate_commands(self):
        for phrase, intent, args in (
            ('Введи в поиск Книги, музыка и кино', "browser.page_search",
             {"query": "Книги, музыка и кино", "submit": False}),
            ('Введи в поиск: Действительно?', "browser.page_search",
             {"query": "Действительно?", "submit": False}),
            ('В поисковике https://search.local:8443 найди «Книги»', "browser.page_search",
             {"query": "Книги", "submit": True, "site": "https://search.local:8443"}),
            ('В поисковике Qwant найди «Атлас неба»', "browser.page_search",
             {"query": "Атлас неба", "submit": True, "site": "Qwant"}),
            ('Найди «react hooks» в поисковике Ecosia', "browser.page_search",
             {"query": "react hooks", "submit": True, "site": "Ecosia"}),
            ('В Google найди Python docs', "browser.page_search",
             {"query": "Python docs", "submit": True, "site": "Google"}),
            ('Type "from A and B" in the search box', "browser.page_search",
             {"query": "from A and B", "submit": False}),
            ("Поставь музыку на паузу на сайте SoundCloud", "browser.video_control",
             {"action": "pause", "site": "SoundCloud"}),
            ("Следующий трек в Firefox", "browser.video_control", {"action": "next", "browser": "firefox"}),
            ("Mute player in the browser", "browser.video_control", {"action": "mute"}),
        ):
            with self.subTest(phrase=phrase):
                command, = default_nlu().parse(phrase)
                self.assertEqual((command.name, command.slots), (intent, args))

    def test_http_addresses_include_idn_and_explicit_local_port(self):
        target = "https://пример.рф:8443/каталог?сорт=дата#новинки"
        encoded = "https://xn--e1afmkfd.xn--p1ai:8443/каталог?сорт=дата#новинки"
        self.assertEqual(browser_url(target), encoded)
        self.assertEqual(browser_url("http://localhost:8080/search"), "http://localhost:8080/search")
        command, = default_nlu().parse("Перейди на " + target)
        self.assertEqual(command.slots, {"url": encoded})
        for malformed in ("file:///C:/foo", "javascript:alert(1)", "https://user@example.org/",
                          "https://example.org:99999/", "https://example.org\\login", "//example.org"):
            self.assertEqual(browser_url(malformed), "", malformed)

    def test_negation_does_not_route_to_browser_player(self):
        command, = default_nlu().parse("Не включай видео в браузере")
        self.assertNotEqual(command.name, "browser.video_control")


class _SiteSurface:
    def __init__(self):
        self.expected = ""
        self.urls = []
        self.calls = []

    def active_browser_page(self, **kwargs):
        return ToolResult.success(url=self.expected or "https://other-engine.org/")

    def enter_browser_search(self, **kwargs):
        self.calls.append(("search", kwargs))
        return ToolResult.success(submitted=kwargs["submit"], results_verified=True)

    def control_browser_media(self, **kwargs):
        self.calls.append(("media", kwargs))
        return ToolResult.success(action=kwargs["action"], verified=True)


class ProBrowserWiringTests(unittest.TestCase):
    def setUp(self):
        self.tier = Tier.PRO
        self.registry = ToolRegistry()
        self.ui = _SiteSurface()
        self.open = Mock(return_value=True)
        self.media = Mock(return_value=True)
        self.manager = Mock()
        self.manager.list_windows.return_value = [WindowInfo(1, "Player", 2, "chrome.exe", foreground=True)]
        access = EntitlementService(default_catalog(), SimpleNamespace(status=lambda: SimpleNamespace(
            plan=self.tier, state=LicenseState.FREE)))
        register_builtin(self.registry, opener=self.open, media_sender=self.media, browser_check=lambda: True,
                         window_manager=self.manager, ui_automation=self.ui, assistant_tier=access.plan)
        self.core = JarvisCore(self.registry, Mock(), gate=access.gate, assistant_tier=access.plan)

    def test_free_cannot_type_in_site_search_or_control_its_player(self):
        self.tier = Tier.FREE
        for phrase in ("В поисковике Qwant найди «Радио»", "Следующий трек в браузере"):
            result = self.core.handle(phrase)
            self.assertFalse(result.ok)
            self.assertEqual(result.results[0].error_code, "plan_required")
        self.assertFalse(self.ui.calls)
        self.open.assert_not_called()
        self.media.assert_not_called()

    def test_named_engine_uses_its_own_page_and_guard_checks_subscription(self):
        self.assertTrue(self.core.handle("В поисковике Qwant найди «Радио»").ok)
        self.open.assert_called_once_with("https://www.qwant.com/")
        name, args = self.ui.calls[0]
        self.assertEqual((name, args["query"], args["expected_url"]), ("search", "Радио", "https://www.qwant.com/"))
        self.assertEqual(args["foreground"](), (1, 2))
        self.tier = Tier.FREE
        self.assertIsNone(args["foreground"]())

    def test_pro_music_action_uses_page_instead_of_global_key(self):
        reply = self.core.handle("Следующий трек")
        self.assertTrue(reply.ok)
        self.assertIn("Плеер переключился", reply.text)
        self.assertEqual([name for name, _ in self.ui.calls], ["media"])
        self.media.assert_not_called()

    def test_explicit_site_never_controls_different_active_domain(self):
        reply = self.core.handle("Поставь музыку на паузу на сайте https://radio.north.org")
        self.assertFalse(reply.ok)
        self.assertEqual(reply.results[0].error_code, "browser_site_mismatch")
        self.assertFalse(self.ui.calls)


class ActiveTabTests(unittest.TestCase):
    url = "https://search.municipal-archive.org/"
    query = "необычный запрос"

    def setUp(self):
        self.root = Node("Window", "Window")
        self.root.NativeWindowHandle = 11
        self.window = (11, 101)
        self.tabs = [Node("First", "TabItem"), Node("Second", "TabItem")]
        for index, tab in enumerate(self.tabs):
            tab.GetRuntimeId = lambda index=index: (1, index)
        self.tabs[0]._pattern.IsSelected = True
        api = _Automation(self.root)
        api.ControlFromHandle = lambda hwnd: self.root if hwnd == self.window[0] else None
        self.ui = WindowsUIAutomation(api)
        self.ui._api = lambda: api
        self.keys = Mock(return_value=True)
        self.text = Mock(return_value=True)
        wait = patch("jarvisai.ui_automation.browser_page._wait", side_effect=lambda probe, _: probe())
        wait.start()
        self.addCleanup(wait.stop)

    def page(self, *elements, url=""):
        self.root._children = [*self.tabs, Node("Page", "Document", list(elements), url=url or self.url)]

    def fill(self, submit=False):
        return enter_search(self.ui, foreground=lambda: self.window, query=self.query, submit=submit,
                            expected_url="", send_keys=self.keys, send_text=self.text)

    def test_searchbox_role_works_on_unlisted_search_engine(self):
        field = Node("Buscar archivos públicos", "Edit")
        field.AriaRole = "searchbox"
        self.page(field)

        def type_in(value):
            field._pattern.Value = value
            return True

        def press(keys):
            if keys == ["enter"]:
                self.page(field, url=self.url + "results?" + urlencode({"term": self.query}))
            return True

        self.text.side_effect, self.keys.side_effect = type_in, press
        result = self.fill(submit=True)
        self.assertTrue(result.ok)
        self.assertTrue(result.data["results_verified"])
        self.text.assert_called_once_with(self.query)
        self.assertEqual([call.args[0] for call in self.keys.call_args_list], [["ctrl", "a"], ["enter"]])

    def test_refuses_password_fields_and_multiple_unfocused_searches(self):
        password = Node("Search", "Edit")
        password.IsPassword = True
        self.page(password)
        self.assertEqual(self.fill().error_code, "browser_search_field_missing")
        self.page(Node("Search", "Edit"), Node("Поиск", "Edit"), password)
        self.assertEqual(self.fill().error_code, "browser_search_ambiguous")
        self.text.assert_not_called()

    def test_tab_change_after_focus_prevents_typing(self):
        field = Node("Search", "Edit")
        self.page(field)

        def focus():
            field.HasKeyboardFocus = True
            self.tabs[0]._pattern.IsSelected = False
            self.tabs[1]._pattern.IsSelected = True

        field.SetFocus = focus
        self.assertEqual(self.fill().error_code, "browser_context_changed")
        self.text.assert_not_called()

    def test_music_pause_and_next_on_a_non_youtube_site(self):
        next_item = Node("Next track", "Button", action=lambda _: self.page(url=self.url + "track/29"))
        pause = Node("Pause track", "Button", action=lambda _: self.page(Node("Play track", "Button"), next_item))
        self.page(pause, next_item)
        paused = control_media(self.ui, foreground=lambda: self.window, action="pause")
        self.assertTrue(paused.data["verified"])
        advanced = control_media(self.ui, foreground=lambda: self.window, action="next")
        self.assertTrue(advanced.data["page_verified"])

    def test_result_stays_unverified_without_observed_state_change(self):
        self.page(Node("Play", "Button", action=lambda _: None))
        result = control_media(self.ui, foreground=lambda: self.window, action="play")
        self.assertTrue(result.ok)
        self.assertFalse(result.data["verified"])

    def test_next_page_button_does_not_count_as_next_track(self):
        action = Mock()
        self.page(Node("Next", "Button", action=action))
        result = control_media(self.ui, foreground=lambda: self.window, action="next")
        self.assertEqual(result.error_code, "browser_media_control_missing")
        action.assert_not_called()

    def test_navigation_verifies_https_redirect_and_encoded_paths(self):
        self.page(url="https://xn--e1afmkfd.xn--p1ai/%D1%82%D0%B5%D1%81%D1%82")
        result = wait_for_browser_url(self.ui, "http://пример.рф/тест", lambda: self.window, 0)
        self.assertTrue(result.data["verified"])
