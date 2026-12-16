from __future__ import annotations

import unittest
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import ToolResult
from jarvisai.entitlements.service import EntitlementService
from jarvisai.licensing.model import LicenseState
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.registry import ToolRegistry
from jarvisai.ui_automation.site_task import run_site_task
from jarvisai.ui_automation.windows import WindowsUIAutomation
from jarvisai.winctl.api import WindowInfo
from tests.test_ui_automation import _Automation, _Control, _Pattern

PHRASE = ('Зайди в яндекс, найди там сайт ИВИ м перейди в него. '
          'На ИВИ в поиске введи: "Один дома 2" и включи видео')
FIRST_PHRASE = ('Зайди в яндекс, найди там сайт ИВИ, зайди на первый сайт. '
                'На ИВИ в поиске введи: "Один дома 2" и включи видео')


class BrowserRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tier = Tier.MAX
        access = EntitlementService(default_catalog(),
                                    SimpleNamespace(status=lambda: SimpleNamespace(
                                        plan=self.tier, state=LicenseState.FREE)))
        self.open = Mock(return_value=True)
        self.launch = Mock(return_value=ToolResult.success())
        self.ui = Mock()
        self.ui.run_site_task.return_value = ToolResult.success(
            "site_playback_verified", site="ivi.ru", title="Один дома 2", playback_verified=True)
        manager = Mock()
        manager.list_windows.return_value = [WindowInfo(1, "Search", 2, "chrome.exe", foreground=True)]
        registry = ToolRegistry()
        register_builtin(registry, opener=self.open, browser_url_launcher=self.launch,
                         ui_automation=self.ui, window_manager=manager,
                         assistant_tier=access.plan)
        self.core = JarvisCore(registry, Mock(), gate=access.gate, assistant_tier=access.plan)

    def test_command_uses_yandex_and_preserves_the_movie_title(self):
        reply = self.core.handle(PHRASE)
        self.assertTrue(reply.ok, reply.text)
        self.assertIn("подтверждено", reply.text)
        outgoing = urlsplit(self.open.call_args.args[0])
        self.assertEqual(outgoing.hostname, "yandex.ru")
        self.assertEqual(parse_qs(outgoing.query), {"text": ["ИВИ"]})
        self.open.assert_called_once()
        args = self.ui.run_site_task.call_args.kwargs
        self.assertEqual((args["site"], args["query"], args["play"]), ("ИВИ", "Один дома 2", True))

    def test_first_site_screenshot_stays_in_one_command(self):
        reply = self.core.handle(FIRST_PHRASE)
        self.assertTrue(reply.ok, reply.text)
        self.assertEqual([intent.name for intent in reply.intents], ["browser.site_task"])
        self.open.assert_called_once()
        args = self.ui.run_site_task.call_args.kwargs
        self.assertEqual((args["position"], args["site"], args["query"]), (1, "ИВИ", "Один дома 2"))

    def test_other_site_engine_and_explicit_browser(self):
        reply = self.core.handle(
            'In Chrome, use Bing to find the site Vimeo, open it, search there for "City, River and Sea" and play it')
        self.assertTrue(reply.ok, reply.text)
        browser, search = self.launch.call_args.args
        self.assertEqual((browser, urlsplit(search).hostname), ("chrome", "www.bing.com"))
        self.assertEqual(self.ui.run_site_task.call_args.kwargs["query"], "City, River and Sea")
        self.open.assert_not_called()

    def test_explicit_address_starts_on_the_site_without_searching_its_name(self):
        url = "https://catalog.aurora-books.org/library"
        reply = self.core.handle(f'Открой сайт {url}. Там найди «Атлас неба» и открой результат')
        self.assertTrue(reply.ok, reply.text)
        self.open.assert_called_once_with(url)
        self.assertEqual(self.ui.run_site_task.call_args.kwargs["direct_url"], url)

    def test_free_never_starts_the_browser_sequence(self):
        self.tier = Tier.FREE
        reply = self.core.handle(PHRASE)
        self.assertFalse(reply.ok)
        self.assertEqual(reply.results[0].error_code, "plan_required")
        self.assertEqual(reply.results[0].data["required_plan"], "pro")
        self.open.assert_not_called()
        self.ui.run_site_task.assert_not_called()

    def test_pro_starts_the_browser_sequence(self):
        self.tier = Tier.PRO
        self.assertTrue(self.core.handle(FIRST_PHRASE).ok)
        self.open.assert_called_once()
        self.ui.run_site_task.assert_called_once()

    def test_open_first_result_prefers_the_current_web_list(self):
        self.tier = Tier.PRO
        self.core.handle("Привет")
        self.core._web_results = (monotonic() + 30, [
            {"url": "https://example.org/guide", "title": "Guide", "host": "example.org"},
        ])
        reply = self.core.handle("Открой первый результат")
        self.assertTrue(reply.ok, reply.text)
        self.open.assert_called_once_with("https://example.org/guide")

    def test_pro_site_search_does_not_put_second_request_in_engine_query(self):
        self.tier = Tier.PRO
        self.ui.run_site_task.return_value = ToolResult.success(
            "site_search_verified", title="три кота", site="ivi.ru", search_verified=True)
        reply = self.core.handle("найди в яндексе иви и найди на иви три кота")
        self.assertTrue(reply.ok, reply.text)
        self.assertIn("Нашёл «три кота»", reply.text)
        outgoing = urlsplit(self.open.call_args.args[0])
        self.assertEqual((outgoing.hostname, parse_qs(outgoing.query)), ("yandex.ru", {"text": ["иви"]}))
        args = self.ui.run_site_task.call_args.kwargs
        self.assertEqual((args["query"], args["search_only"], args["play"]), ("три кота", True, False))

    def test_distinct_website_names_require_clarification(self):
        self.tier = Tier.PRO
        reply = self.core.handle("найди в яндексе иви и найди на рутубе три кота")
        self.assertTrue(reply.needs_input, reply.text)
        self.open.assert_not_called()
        self.ui.run_site_task.assert_not_called()

    def test_search_field_without_playback_or_further_navigation(self):
        self.tier = Tier.PRO
        self.ui.run_site_task.return_value = ToolResult.success("site_search_verified", site="ivi.ru", title="Три кота")
        reply = self.core.handle('Зайди в яндекс, найди там сайт ИВИ, открой первый результат. '
                                 'На ИВИ в поиске введи «Три кота»')
        self.assertTrue(reply.ok, reply.text)
        args = self.ui.run_site_task.call_args.kwargs
        self.assertEqual((args["query"], args["position"], args["search_only"], args["play"]),
                         ("Три кота", 1, True, False))

    def test_search_engine_after_site_name(self):
        self.tier = Tier.PRO
        self.assertTrue(self.core.handle("Найди сайт Vimeo в Bing и поищи там город и река").ok)
        parsed = urlsplit(self.open.call_args.args[0])
        self.assertEqual((parsed.hostname, parse_qs(parsed.query)), ("www.bing.com", {"q": ["Vimeo"]}))

    def test_english_site_search_keeps_quoted_title(self):
        self.tier = Tier.PRO
        reply = self.core.handle('Use Bing to find the site Vimeo, open it, search there for "City, River and Sea"')
        self.assertTrue(reply.ok, reply.text)
        args = self.ui.run_site_task.call_args.kwargs
        self.assertEqual((args["query"], args["search_only"], args["play"]), ("City, River and Sea", True, False))


class Node(_Control):
    def __init__(self, label, kind, children=(), *, url="", action=None):
        super().__init__(label, kind, children, pattern=_Pattern(action))
        self._pattern.Value = url
        self.HelpText = url if kind == "Hyperlink" else ""
        self.HasKeyboardFocus = False
        self.IsPassword = False

    def GetValuePattern(self):
        return self._pattern

    def GetInvokePattern(self):
        return self._pattern if self._pattern.action else None

    def SetFocus(self):
        self.HasKeyboardFocus = True


class VisibleSiteTests(unittest.TestCase):
    search = "https://yandex.ru/search/?text=%D0%98%D0%92%D0%98"
    home = "https://www.ivi.ru/"
    movie = "https://www.ivi.ru/watch/home-alone-2"
    title = "Один дома 2"

    def setUp(self):
        self.window = Node("Browser", "Window")
        self.window.NativeWindowHandle = 11
        self.identity = (11, 101)
        automation = _Automation(self.window)
        automation.ControlFromHandle = lambda _hwnd: self.window
        self.ui = WindowsUIAutomation(automation)
        self.events = []
        self.tabs = [Node("Поиск", "TabItem"), Node("Сайт", "TabItem")]
        for index, tab in enumerate(self.tabs):
            tab.GetRuntimeId = lambda index=index: (1, index)
        self.select_tab(0)
        self.input = Node("Поиск", "Edit")
        self.landed_home = self.home
        self.site = "ИВИ"
        self.play = True
        self.search_only = False
        self.position = 0
        self.page(self.search, "Выдача", [
            Node("Реклама", "Hyperlink", url="https://ads.bad-cinema.ru/"),
            Node("Иви — онлайн-кинотеатр", "Hyperlink", url=self.home),
        ])
        self.watch_action = lambda _: self.page(self.movie, self.title, [Node("Пауза", "Button")])
        self.wait = patch("jarvisai.ui_automation.site_task._wait", side_effect=lambda fn, _time: fn())
        self.wait.start()
        self.addCleanup(self.wait.stop)

    def select_tab(self, index):
        for number, tab in enumerate(self.tabs):
            tab._pattern.IsSelected = number == index

    def page(self, url, title, children):
        self.window._children = [*self.tabs, Node(title, "Document", children, url=url)]

    def navigate(self, url, guard):
        self.assertEqual(guard(), self.identity)
        self.events.append(url)
        if url.rstrip("/") == self.home.rstrip("/"):
            self.page(self.landed_home, "Главная", [Node("Поиск", "Button", action=lambda _: self.page(
                self.landed_home + "search", "Поиск", [self.input]))])
        else:
            self.page(url, self.title, [Node("Смотреть", "Button", action=self.watch_action)])
        return ToolResult.success()

    def keys(self, keys):
        self.events.append(keys)
        if keys == ["enter"]:
            self.page(self.landed_home + "search", "Поиск", [
                Node("Один дома", "Hyperlink", url=self.home + "watch/wrong"),
                Node(self.title + ": трейлер", "Hyperlink", url=self.home + "watch/trailer"),
                Node(self.title + ": Затерянный в Нью-Йорке", "Hyperlink", url=self.movie),
            ])
        return True

    def text(self, text):
        self.input._pattern.Value = text
        self.events.append(text)
        return True

    @patch("jarvisai.ui_automation.windows.sys.platform", "win32")
    def run_task(self):
        return run_site_task(self.ui, search_url=self.search, site=self.site, query=self.title, play=self.play,
                             foreground=lambda: self.identity, navigate=self.navigate,
                             send_keys=self.keys, send_text=self.text, position=self.position, search_only=self.search_only)

    def test_follows_the_site_search_and_confirms_playback(self):
        result = self.run_task()
        self.assertTrue(result.ok, result.error_code)
        self.assertTrue(result.data["playback_verified"])
        self.assertEqual(self.events, [self.home, ["ctrl", "a"], self.title, ["enter"], self.movie])

    def test_search_only_verifies_results_without_opening_a_title(self):
        self.search_only = True
        self.play = False
        result = self.run_task()
        self.assertTrue(result.data.get("search_verified"), result.error_code)
        self.assertEqual(self.events, [self.home, ["ctrl", "a"], self.title, ["enter"]])

    def test_play_click_without_observed_playback_is_a_failure(self):
        self.watch_action = Mock()
        result = self.run_task()
        self.watch_action.assert_called_once()
        self.assertEqual(result.error_code, "site_task_play")

    def test_focus_loss_prevents_typing(self):
        def change_window():
            self.identity = None
            self.input.HasKeyboardFocus = True

        self.input.SetFocus = change_window
        self.assertEqual(self.run_task().error_code, "site_task_focus")
        self.assertEqual(self.events, [self.home])

    def test_access_wall_is_left_for_the_user(self):
        pay = Mock()

        def block(_):
            self.page(self.movie, self.title, [Node("Оформить подписку", "Button", action=pay)])

        self.watch_action = block
        result = self.run_task()
        # Access walls can appear in response to a play request.
        self.assertEqual(result.error_code, "site_task_access")
        pay.assert_not_called()

    def test_does_not_choose_between_two_matching_results(self):
        original = self.keys

        def keys(keys):
            if keys != ["enter"]:
                return original(keys)
            self.page(self.home + "search", "Поиск", [
                Node(self.title, "Hyperlink", url=self.movie),
                Node(self.title, "Hyperlink", url=self.home + "watch/alternate"),
            ])
            return True

        self.keys = keys
        self.assertEqual(self.run_task().error_code, "site_task_result")
        self.assertNotIn(self.movie, self.events)

    def test_advertisement_pause_is_not_movie_playback(self):
        self.watch_action = lambda _: self.page(self.movie, self.title, [
            Node("Пропустить рекламу", "Button"),
            Node("Пауза", "Button"),
        ])
        self.assertEqual(self.run_task().error_code, "site_task_play")

    def test_first_result_with_hidden_destination_opens_known_site(self):
        self.position = 1
        self.page(self.search, "Выдача", [
            Node("Яндекс Картинки", "Hyperlink", url="https://yandex.ru/images/"),
            Node("Реклама", "Hyperlink", url="https://ads.bad-cinema.ru/"),
            Node("Иви — онлайн-кинотеатр", "Hyperlink", [Node("Иви", "Heading")],
                 url="https://yandex.ru/clck/jsredir?opaque=1"),
            Node("Другой кинотеатр", "Hyperlink", [Node("Другой", "Heading")],
                 url="https://unrelated-cinema.ru/"),
        ])
        result = self.run_task()
        self.assertTrue(result.ok, result.error_code)
        self.assertEqual(self.events, [self.home.rstrip("/"), ["ctrl", "a"], self.title, ["enter"], self.movie])

    def test_different_first_site_is_not_opened_or_replaced(self):
        self.position = 1
        self.page(self.search, "Выдача", [
            Node("Сайт с обзором Иви", "Hyperlink", [Node("Обзор", "Heading")],
                 url="https://review-cinema.ru/"),
            Node("Иви — онлайн-кинотеатр", "Hyperlink", [Node("Иви", "Heading")], url=self.home),
        ])
        result = self.run_task()
        self.assertEqual(result.error_code, "site_task_order_mismatch")
        self.assertFalse(self.events)
        self.position = 2
        self.assertTrue(self.run_task().ok)

    def test_named_site_without_visible_results_uses_known_address(self):
        self.page(self.search, "Выдача", [])
        self.assertTrue(self.run_task().ok)
        self.assertEqual(self.events[0], self.home.rstrip("/"))

    def test_numbered_result_without_observable_rows_stops(self):
        self.position = 1
        self.page(self.search, "Выдача", [])
        self.assertEqual(self.run_task().error_code, "site_task_order_unavailable")
        self.assertFalse(self.events)

    def test_browser_address_handoff_is_not_confirmed_navigation(self):
        self.navigate = Mock(return_value=ToolResult.success("address_entered"))
        result = self.run_task()
        self.navigate.assert_called_once()
        self.assertEqual(result.error_code, "site_task_open")
        self.assertFalse(self.events)

    def test_redirect_to_official_domain_keeps_search_and_playback(self):
        self.position = 1
        self.landed_home = "https://www.ivi.tv/"
        self.input.Name = "Фильмы, сериалы, жанры и персоны"
        self.movie = self.landed_home + "watch/home-alone-2"
        result = self.run_task()
        self.assertTrue(result.ok, result.error_code)
        self.assertEqual(result.data["site"], "ivi.tv")
        self.assertTrue(result.data["playback_verified"])
        self.assertEqual(self.events, [self.home, ["ctrl", "a"], self.title, ["enter"], self.movie])

    def test_official_alternate_domain_is_valid_as_the_first_result(self):
        self.position = 1
        self.home = self.landed_home = "https://ivi.tv/"
        self.movie = self.home + "watch/home-alone-2"
        self.page(self.search, "Выдача", [Node("Иви", "Hyperlink", url=self.home)])
        result = self.run_task()
        self.assertTrue(result.ok, result.error_code)
        self.assertEqual(self.events[0], self.home)

    def test_redirect_to_imitation_domain_stops_before_search_input(self):
        self.position = 1
        self.landed_home = "https://ivi.tv.spoof-cinema.ru/"
        result = self.run_task()
        self.assertEqual(result.error_code, "site_task_open")
        self.assertEqual(self.events, [self.home])

    def test_first_result_can_open_a_verified_new_tab(self):
        self.position = 1

        def click(_):
            self.select_tab(1)
            self.page(self.home, "Иви", [self.input])

        self.page(self.search, "Выдача", [Node("Иви", "Hyperlink", url=self.home, action=click)])
        result = self.run_task()
        self.assertTrue(result.ok, result.error_code)
        self.assertTrue(result.data["playback_verified"])
        self.assertEqual(self.events, [["ctrl", "a"], self.title, ["enter"], self.movie])

    def test_navigation_rebinds_when_browser_recreates_tab_accessibility_id(self):
        self.position = 1
        original = self.navigate

        def navigate(url, guard):
            result = original(url, guard)
            if url == self.home:
                self.tabs[0].GetRuntimeId = lambda: (2, 0)
            return result

        self.navigate = navigate
        result = self.run_task()
        self.assertTrue(result.ok, result.error_code)
        self.assertEqual(self.events, [self.home, ["ctrl", "a"], self.title, ["enter"], self.movie])

    def test_unrelated_same_domain_tab_is_not_used_after_click(self):
        self.position = 1

        def click(_):
            self.select_tab(1)
            self.page(self.home + "account", "Аккаунт", [self.input])

        self.page(self.search, "Выдача", [Node("Иви", "Hyperlink", url=self.home, action=click)])
        self.assertEqual(self.run_task().error_code, "site_task_focus")
        self.assertFalse(self.events)

    def test_exact_destination_in_another_browser_process_is_not_adopted(self):
        self.position = 1

        def click(_):
            self.identity = (12, 102)
            self.window.ProcessId = 102
            self.window.NativeWindowHandle = 12
            self.select_tab(1)
            self.page(self.home, "Иви", [self.input])

        self.page(self.search, "Выдача", [Node("Иви", "Hyperlink", url=self.home, action=click)])
        self.assertEqual(self.run_task().error_code, "site_task_focus")
        self.assertFalse(self.events)

    def test_unknown_site_uses_discovered_path_and_relative_search_result(self):
        self.site = "Aurora Books"
        self.search = "https://www.google.com/search?q=Aurora+Books"
        self.home = self.landed_home = "https://catalog.aurora-books.org/collections/astronomy/"
        self.title = "Atlas of the Sky"
        self.movie = "https://catalog.aurora-books.org/books/atlas"
        self.input.Name = ""
        self.input.AriaRole = "searchbox"
        self.page(self.search, "Search", [Node("Aurora Books — Catalog", "Hyperlink", url=self.home)])
        original = self.keys

        def keys(keys):
            if keys != ["enter"]:
                return original(keys)
            self.page(self.home + "search", "Search", [Node(self.title, "Hyperlink", url="/books/atlas")])
            return True

        self.keys = keys
        self.play = False
        result = self.run_task()
        self.assertTrue(result.ok, result.error_code)
        self.assertEqual(result.data["site"], "catalog.aurora-books.org")
        self.assertEqual(self.events[-1], self.movie)
