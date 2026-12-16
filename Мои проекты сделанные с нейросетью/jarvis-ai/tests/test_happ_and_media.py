from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import quote_plus

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import default_nlu
from jarvisai.core.types import ResultStatus
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.ui_automation.windows import WindowsUIAutomation
from jarvisai.winctl.api import WindowInfo


class _Control:
    def __init__(self, kind, name="", *, children=(), action=None, select=None, value=""):
        self.ControlTypeName = kind + "Control"
        self.Name = name
        self.IsEnabled = True
        self.IsOffscreen = False
        self.children = list(children)
        self.action = action
        self.select = select
        self.value = value
        self.IsSelected = False

    def GetChildren(self):
        return self.children

    def GetInvokePattern(self):
        return SimpleNamespace(Invoke=self.action) if self.action else None

    def GetSelectionItemPattern(self):
        return self if self.select else None

    def GetLegacyIAccessiblePattern(self):
        return SimpleNamespace(Value=self.value)

    def Select(self):
        self.select()


class _UI(WindowsUIAutomation):
    def __init__(self, root):
        super().__init__()
        self.root = root
        self.root.NativeWindowHandle = 8
        self.root.ProcessId = 9

    def _api(self):
        return SimpleNamespace(ControlFromHandle=lambda hwnd: self.root if hwnd == 8 else None)


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        # Poll once per state in synchronous fixtures. No live UI or network.
        tick = patch("jarvisai.ui_automation.integrations._wait", side_effect=lambda probe, _: probe())
        tick.start()
        self.addCleanup(tick.stop)

    def _core(self, process, children, *, opener=None, app_launcher=None, windows=None):
        root = _Control("Window", children=children)
        api = _UI(root)
        win = WindowInfo(8, process, 9, process, foreground=True)
        manager = SimpleNamespace(list_windows=windows or (lambda _name=None: [win]))
        registry = ToolRegistry()
        register_builtin(registry, ui_automation=api, window_manager=manager, opener=opener,
                         app_launcher=app_launcher)
        return JarvisCore(registry, lambda _: True), root

    def test_routes_compound_commands_without_losing_names(self):
        cases = {
            "Открой Хаб и запусти сервер «Германия 2»": ("app.happ_connect", "profile", "Германия 2"),
            "Подключись к профилю NL 01 в Happ": ("app.happ_connect", "profile", "NL 01"),
            "Open Happ and connect to server UK 2": ("app.happ_connect", "profile", "UK 2"),
            "Найди песню Earth, Wind & Fire и включи первый сайт": (
                "web.play_media", "query", "Earth, Wind & Fire"),
            "Найди песню Queen, включи первый сайт и включи музыку": (
                "web.play_media", "query", "Queen"),
            "Включи видео Cats and Dogs на YouTube": ("web.play_media", "query", "Cats and Dogs"),
            "Find the song A-ha Take On Me and play the first result": (
                "web.play_media", "query", "A-ha Take On Me"),
        }
        nlu = default_nlu()
        for phrase, (intent, slot, value) in cases.items():
            with self.subTest(phrase=phrase):
                intents = nlu.parse(phrase)
                self.assertEqual(len(intents), 1)
                self.assertEqual((intents[0].name, intents[0].slots[slot]), (intent, value))
        self.assertEqual(nlu.parse("найди видео про космос")[0].name, "web.youtube")
        for phrase in ("не включай видео кошки", "не подключайся к серверу UK в Happ",
                       "включи песню Queen, но не включай", "включи музыку погромче"):
            self.assertFalse(any(i.name in {"app.happ_connect", "web.play_media"} for i in nlu.parse(phrase)))

    def test_launches_happ_selects_exact_profile_and_checks_connection(self):
        actions = []
        wrong = _Control("ListItem", "Германия 20", select=Mock())
        target = _Control("ListItem", "🇩🇪 Германия 2")
        target.select = lambda: setattr(target, "IsSelected", True)
        power = _Control("Button", "Подключиться")
        power.action = lambda: (actions.append(target.IsSelected), setattr(power, "Name", "Отключиться"))
        win = WindowInfo(8, "Happ", 9, "happ.exe")
        windows = lambda name: [win] if actions else []
        launch = Mock(side_effect=lambda _: actions.append("launch") or True)
        core, _ = self._core("happ.exe", [wrong, target, power], app_launcher=launch, windows=windows)
        with patch("jarvisai.tools.builtin.time.sleep"):
            reply = core.handle("Открой Happ и запусти сервер Германия 2")
        self.assertTrue(reply.ok)
        launch.assert_called_once_with("happ")
        self.assertEqual(actions, ["launch", True])
        wrong.select.assert_not_called()
        self.assertEqual(reply.text, "Подключился к серверу «Германия 2» в Happ.")

        again = core.handle("Подключись в Happ к серверу Германия 2")
        self.assertTrue(again.results[0].data["already"])
        self.assertEqual(actions, ["launch", True])

    def test_happ_switches_only_after_disconnect_and_rechecks_status(self):
        clicks = []
        target = _Control("ListItem", "UK 2")
        power = _Control("Button", "Disconnect")
        target.select = lambda: (
            clicks.append("select"), setattr(target, "IsSelected", power.Name == "Connect"))
        power.action = lambda: (
            clicks.append(power.Name), setattr(power, "Name", "Connect")
            if power.Name == "Disconnect" else None)
        core, _ = self._core("happ.exe", [target, power])
        reply = core.handle("Connect to server UK 2 in Happ")
        self.assertEqual(clicks, ["Disconnect", "select", "Connect"])
        self.assertFalse(reply.ok)
        self.assertEqual(reply.results[0].status, ResultStatus.UNCONFIRMED)

    def test_happ_does_not_disconnect_when_name_is_duplicate_or_absent(self):
        power = _Control("Button", "Disconnect", action=Mock())
        profile = _Control("ListItem", "UK 2", select=Mock())
        duplicate = _Control("ListItem", "🇬🇧 UK 2", select=Mock())
        core, _ = self._core("happ.exe", [profile, duplicate, power])
        for name, status in (("UK 2", ResultStatus.AMBIGUOUS), ("UK 20", ResultStatus.NOT_FOUND)):
            reply = core.handle("Connect to server " + name + " in Happ")
            self.assertEqual(reply.results[0].status, status)
        power.action.assert_not_called()

    def test_media_plays_first_watch_result_and_checks_pause_control(self):
        query = "Earth, Wind & Fire"
        search = "https://www.youtube.com/results?search_query=" + quote_plus(query)
        url = "https://www.youtube.com/watch?v=abcdefghijk"
        clicks = []
        play = _Control("Button", "Воспроизвести (k)")
        play.action = lambda: (clicks.append("play"), setattr(play, "Name", "Пауза (k)"))
        page = _Control("Document", value=search)
        ad = _Control("Hyperlink", "Ad", value="https://example.com/watch?v=abcdefghijk", action=Mock())
        link = _Control("Hyperlink", "First video", value=url)
        link.action = lambda: (
            clicks.append("watch"), setattr(page, "value", url), setattr(page, "children", [play]))
        second = _Control("Hyperlink", "Second video", value=url.replace("abc", "ABC"), action=Mock())
        page.children = [ad, link, second]
        opener = Mock(return_value=True)
        core, _ = self._core("chrome.exe", [page], opener=opener)
        reply = core.handle(f"Найди песню {query} и включи первый сайт")
        self.assertTrue(reply.ok)
        self.assertEqual(reply.results[0].data["url"], url)
        self.assertEqual(clicks, ["watch", "play"])
        opener.assert_called_once_with(search)
        ad.action.assert_not_called()
        second.action.assert_not_called()

    def test_opened_video_without_playback_is_not_success(self):
        url = "https://www.youtube.com/watch?v=abcdefghijk"
        page = _Control("Document", value="https://www.youtube.com/results?search_query=Queen")
        link = _Control("Hyperlink", "Video", value=url)
        page.children = [link]

        def opener(value):
            if value == url:
                page.value = url
                page.children = []
            return True

        core, _ = self._core("msedge.exe", [page], opener=opener)
        reply = core.handle("Включи песню Queen")
        self.assertFalse(reply.ok)
        self.assertEqual(reply.results[0].error_code, "media_play_unconfirmed")
        self.assertEqual(reply.results[0].data["url"], url)

    def test_media_does_not_touch_links_in_an_unrelated_tab(self):
        link = _Control("Hyperlink", "Video", value="https://www.youtube.com/watch?v=abcdefghijk", action=Mock())
        page = _Control("Document", value="https://www.youtube.com/results?search_query=Other", children=[link])
        core, _ = self._core("chrome.exe", [page], opener=lambda _: True)
        reply = core.handle("Play the song Queen")
        self.assertFalse(reply.ok)
        self.assertEqual(reply.results[0].error_code, "media_result_unavailable")
        link.action.assert_not_called()
