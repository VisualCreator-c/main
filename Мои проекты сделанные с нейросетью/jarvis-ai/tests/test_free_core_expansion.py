from __future__ import annotations

import sys
import types
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvisai.agent.nlu import default_nlu
from jarvisai.agent.planner import Planner
from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import Intent, ToolResult
from jarvisai.security.policy import Channel
from jarvisai.tools.builtin import (
    _app_match_score, _capture_screenshot, _find_start_app_id, _find_start_menu_shortcut,
    _minimize_all_windows, _process_matches_app, _close_named_app,
    _send_windows_keys, _send_windows_text, _window_action, register_builtin,
)
from jarvisai.agent.responder import Responder
from jarvisai.tools.registry import ToolRegistry
from jarvisai.storage.history import redact_args


class FreeCoreExpansionTests(unittest.TestCase):
    def test_explicit_english_lookup_does_not_depend_on_classifier_confidence(self):
        nlu = default_nlu()
        phrases = ("Look up the capital of Australia", "Please look up opening hours for the museum")
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                intent, = nlu.parse(phrase)
                self.assertEqual(intent.name, "web.search")
                self.assertEqual(intent.slots["query"], phrase.split(" up ", 1)[1])
        self.assertEqual(nlu.parse("Look up this app")[0].name, "app.info")

    def test_window_close_falls_back_to_alt_f4_when_wm_close_is_rejected(self):
        class RejectingWindowApi:
            def __init__(self): self.keys = []
            def GetForegroundWindow(self): return 123
            def PostMessageW(self, *_args): return 0
            def keybd_event(self, key, _scan, flags, _extra): self.keys.append((key, flags))
        api = RejectingWindowApi()
        result = _window_action("close", api)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.message, "close_requested_alt_f4")
        self.assertIn((0x12, 0), api.keys)  # Alt down
        self.assertIn((0x73, 0), api.keys)  # F4 down

    def test_minecraft_launcher_close_is_routed_to_named_app_executor(self):
        from jarvisai.agent.core import JarvisCore
        from jarvisai.tools.registry import ToolRegistry
        calls = []
        registry = ToolRegistry()
        register_builtin(registry, app_closer=lambda name: calls.append(name) or ToolResult.success("closed"))
        core = JarvisCore(registry, lambda _req: Channel.UI, nlu=default_nlu())
        reply = core.handle("закрой Minecraft Launcher")
        self.assertTrue(reply.ok, reply.text)
        self.assertEqual(calls, ["minecraft_launcher"])

    def test_close_unknown_app_matches_exact_process_executable_name(self):
        class Proc:
            info = {"pid": 4242, "name": "ExampleApp.exe", "exe": r"C:\Apps\ExampleApp.exe", "cmdline": []}

        class FakeApi:
            def __init__(self): self.exists = {101}; self.visible = {101}
            def EnumWindows(self, callback, _lparam): callback(101, 0); return 1
            def IsWindowVisible(self, hwnd): return hwnd in self.visible
            def IsWindow(self, hwnd): return hwnd in self.exists
            def GetWindowThreadProcessId(self, _hwnd, pid_ptr): pid_ptr._obj.value = 4242; return 1
            def GetWindowTextLengthW(self, _hwnd): return 0
            def GetWindowTextW(self, _hwnd, _buffer, _size): return 0
            def PostMessageW(self, hwnd, message, _wparam, _lparam):
                if message == 0x0010:
                    self.exists.discard(hwnd); self.visible.discard(hwnd)
                return 1
            def GetForegroundWindow(self): return 101
            def keybd_event(self, *_args): return None

        api = FakeApi()
        import psutil
        with patch("psutil.process_iter", return_value=[Proc()]), \
                patch("jarvisai.tools.builtin.sys.platform", "win32"):
            result = _close_named_app("ExampleApp", api=api)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data["windows_closed"], 1)

    def test_minecraft_launcher_process_match_does_not_match_game_process_by_name_only(self):
        self.assertFalse(_process_matches_app("minecraft_launcher", {"name": "Minecraft.exe",
                                                                        "exe": r"C:\Games\Minecraft.exe"}))
        self.assertTrue(_process_matches_app("minecraft_launcher", {"name": "Minecraft.exe",
                                                                       "exe": r"C:\Minecraft Launcher\Minecraft.exe"}))
        self.assertTrue(_process_matches_app("minecraft_launcher", {"name": "MinecraftLauncher.exe"}))

    def test_named_minecraft_launcher_window_is_closed_by_title_and_verified(self):
        class Proc:
            info = {"pid": 4242, "name": "ApplicationFrameHost.exe", "exe": r"C:\Windows\ApplicationFrameHost.exe",
                    "cmdline": []}

        class FakeApi:
            def __init__(self): self.exists = {101}; self.visible = {101}
            def EnumWindows(self, callback, _lparam): callback(101, 0); return 1
            def IsWindowVisible(self, hwnd): return hwnd in self.visible
            def IsWindow(self, hwnd): return hwnd in self.exists
            def GetWindowThreadProcessId(self, _hwnd, pid_ptr): pid_ptr._obj.value = 4242; return 1
            def GetWindowTextLengthW(self, _hwnd): return len("Minecraft Launcher")
            def GetWindowTextW(self, _hwnd, buffer, _size): buffer.value = "Minecraft Launcher"; return len(buffer.value)
            def PostMessageW(self, hwnd, message, _wparam, _lparam):
                if message == 0x0010:
                    self.exists.discard(hwnd); self.visible.discard(hwnd)
                return 1
            def GetForegroundWindow(self): return 101
            def keybd_event(self, *_args): return None

        api = FakeApi()
        import psutil  # import before patching platform; psutil selects its backend at import time
        with patch("psutil.process_iter", return_value=[Proc()]), \
                patch("jarvisai.tools.builtin.sys.platform", "win32"):
            result = _close_named_app("minecraft_launcher", api=api)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data["windows_closed"], 1)
        self.assertNotIn(101, api.exists)

    def test_minimize_all_retries_windows_and_reports_partial_failure_truthfully(self):
        class FakeApi:
            def __init__(self, stubborn=()):
                self.windows = (101, 102)
                self.stubborn = set(stubborn)
                self.minimized = set()
                self.keys = []
            def EnumWindows(self, callback, _lparam):
                for hwnd in self.windows: callback(hwnd, 0)
                return 1
            def IsWindowVisible(self, hwnd): return hwnd in self.windows
            def IsIconic(self, hwnd): return hwnd in self.minimized
            def GetClassNameW(self, _hwnd, buffer, _size): buffer.value = "AppWindow"; return 9
            def ShowWindowAsync(self, hwnd, _cmd):
                if hwnd not in self.stubborn: self.minimized.add(hwnd)
                return 1
            def ShowWindow(self, hwnd, _cmd):
                if hwnd not in self.stubborn: self.minimized.add(hwnd)
                return 1
            def PostMessageW(self, hwnd, _msg, _wp, _lp): return 1
            def keybd_event(self, key, _scan, flags, _extra): self.keys.append((key, flags))

        with patch("jarvisai.tools.builtin.time.sleep", return_value=None):
            complete = _minimize_all_windows(FakeApi())
            partial = _minimize_all_windows(FakeApi(stubborn={102}))
        self.assertTrue(complete.ok, complete.message)
        self.assertFalse(partial.ok, partial.message)
        self.assertEqual(partial.error_code, "partial_minimize")
        self.assertEqual(partial.data["windows_minimized"], 1)
        self.assertEqual(partial.data["windows_remaining"], 1)
        self.assertEqual(partial.data["shortcut"], "Win+M")

    def test_named_disk_reports_the_requested_volume(self):
        registry = ToolRegistry()
        register_builtin(registry)
        core = JarvisCore(registry, lambda _: Channel.UI, nlu=default_nlu())
        usage = SimpleNamespace(free=8 * 2**30, total=16 * 2**30, percent=50)
        with patch("psutil.disk_usage", return_value=usage) as disk, patch("jarvisai.tools.builtin.sys.platform", "win32"):
            reply = core.handle("Сколько свободного места на диске D:")
            self.assertTrue(reply.ok, reply.text)
            self.assertIn("диске D: 8.0 ГБ", reply.text)
            disk.assert_called_once_with("D:\\")
            disk.side_effect = FileNotFoundError()
            reply = core.handle("How much free space is left on drive E?")
        self.assertFalse(reply.ok, reply.text)
        self.assertEqual(reply.text, "Drive E: is unavailable.")

    def test_unnamed_disk_query_reads_system_drive_on_windows(self):
        registry = ToolRegistry()
        register_builtin(registry)
        core = JarvisCore(registry, lambda _: Channel.UI, nlu=default_nlu())
        usage = SimpleNamespace(free=12 * 2**30, total=16 * 2**30, percent=25)
        with (patch("psutil.disk_usage", return_value=usage) as disk,
              patch("jarvisai.tools.builtin.sys.platform", "win32"),
              patch.dict("os.environ", {"SystemDrive": "C:"})):
            reply = core.handle("Сколько свободного места на диске?")
        self.assertTrue(reply.ok, reply.text)
        self.assertIn("12.0 ГБ", reply.text)
        disk.assert_called_once_with("C:\\")

    def test_performance_tool_is_registered_and_nlu_routes_to_it(self):
        called = []
        registry = ToolRegistry()
        register_builtin(registry, performance_opener=lambda: called.append(True) or ToolResult.success("opened"))
        intent = default_nlu().parse("покажи производительность компьютера")[0]
        self.assertEqual(intent.name, "system.performance")
        result = registry.get("system.performance").handler()
        self.assertTrue(result.ok)
        self.assertEqual(called, [True])

    def test_system_info_intents_distinguish_cpu_and_ram(self):
        nlu = default_nlu()
        cpu = nlu.parse("какой у меня процессор")[0]
        ram = nlu.parse("сколько оперативной памяти")[0]
        self.assertEqual((cpu.name, cpu.slots["what"]), ("system.info", "cpu"))
        self.assertEqual((ram.name, ram.slots["what"]), ("system.info", "ram"))

    def test_app_open_none_is_a_clean_failure_not_an_exception(self):
        registry = ToolRegistry()
        register_builtin(registry, app_launcher=lambda _name: True)
        result = registry.get("app.open").handler(name=None)
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_args")

    def test_music_app_aliases_are_deterministic(self):
        cases = {
            "открой Spotify": "spotify",
            "запусти спотифай": "spotify",
            "открой Яндекс Музыку": "yandex_music",
            "включи yandex music": "yandex_music",
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                self.assertEqual(intent.name, "app.open")
                self.assertEqual(intent.slots["app"], expected)

    def test_music_apps_open_safe_targets(self):
        opened = []
        launched = []
        registry = ToolRegistry()
        register_builtin(registry, opener=lambda url: opened.append(url) or True,
                         app_launcher=lambda name: launched.append(name) or False)
        self.assertTrue(registry.get("app.open").handler(name="spotify").ok)
        self.assertTrue(registry.get("app.open").handler(name="yandex_music").ok)
        self.assertEqual(launched, ["spotify", "yandex_music"])
        self.assertEqual(opened, ["https://open.spotify.com/", "https://music.yandex.ru/"])

    def test_browser_address_phrases_keep_exact_text(self):
        cases = (
            ("введи в адресную строку браузера youtube.com", "youtube.com"),
            ("в браузере напиши Python 3 tutorial", "Python 3 tutorial"),
            ("напиши в браузере cats and dogs", "cats and dogs"),
        )
        for phrase, expected in cases:
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                self.assertEqual(intent.name, "browser.address")
                self.assertEqual(intent.slots["text"], expected)

    def test_browser_shortcuts_plan_to_whitelisted_key_chords(self):
        expected = {
            "открой новую вкладку": ["ctrl", "t"],
            "закрой вкладку": ["ctrl", "w"],
            "верни закрытую вкладку": ["ctrl", "shift", "t"],
            "обнови страницу": ["ctrl", "r"],
            "назад": ["alt", "left"],
            "вперёд": ["alt", "right"],
        }
        registry = ToolRegistry()
        register_builtin(registry, keyboard_sender=lambda _keys: True)
        for phrase, keys in expected.items():
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                plan = Planner(registry).plan(intent)
                self.assertEqual(plan.steps[0].tool, "keyboard.press")
                self.assertEqual(plan.steps[0].args["keys"], keys)

    def test_browser_search_and_address_bar_are_distinct_commands(self):
        cases = {
            "напиши котики и мемы в поисковике": ("browser.search", "query", "котики и мемы"),
            "напиши в поисковике погода завтра": ("browser.search", "query", "погода завтра"),
            "напиши в адресной строке example.com": ("browser.address", "text", "example.com"),
            "введи в адресную строку браузера github.com": ("browser.address", "text", "github.com"),
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                self.assertEqual((intent.name, intent.slots.get(expected[1])), (expected[0], expected[2]))

    def test_browser_search_types_and_submits_in_active_browser(self):
        actions = []
        registry = ToolRegistry()
        register_builtin(registry, browser_check=lambda: True,
                         keyboard_sender=lambda keys: actions.append(("keys", keys)) or True,
                         text_sender=lambda text: actions.append(("text", text)) or True)
        result = registry.get("browser.search").handler(query="cats and dogs")
        self.assertTrue(result.ok)
        self.assertEqual(actions, [("keys", ["ctrl", "l"]), ("text", "cats and dogs"),
                                   ("keys", ["enter"])])

    def test_working_directory_is_default_for_open_create_and_find(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "meeting-notes.txt").write_text("notes", encoding="utf-8")
            registry = ToolRegistry()
            register_builtin(registry, working_directory=lambda: root,
                             opener=lambda _url: True)
            found = registry.get("files.find").handler(query="meeting notes")
            self.assertTrue(found.ok)
            self.assertTrue(str(root) in found.data["paths"][0])
            opened = registry.get("files.open_folder").handler()
            self.assertTrue(opened.ok)
            self.assertEqual(Path(opened.data["path"]), root.resolve())
            created = registry.get("files.create_folder").handler(name="New Folder")
            self.assertTrue(created.ok)
            self.assertTrue((root / "New Folder").is_dir())

    def test_browser_address_checks_foreground_and_sends_in_order(self):
        actions = []
        registry = ToolRegistry()
        register_builtin(registry, browser_check=lambda: True,
                         keyboard_sender=lambda keys: actions.append(("keys", keys)) or True,
                         text_sender=lambda text: actions.append(("text", text)) or True)
        result = registry.get("browser.address").handler(text="example.com", submit=True)
        self.assertTrue(result.ok)
        self.assertEqual(actions, [("keys", ["ctrl", "l"]), ("text", "example.com"), ("keys", ["enter"])])

    def test_browser_address_uses_alt_d_or_f6_when_ctrl_l_is_unavailable(self):
        actions = []
        def send(keys):
            actions.append(("keys", list(keys)))
            return list(keys) != ["ctrl", "l"]
        registry = ToolRegistry()
        register_builtin(registry, browser_check=lambda: True, keyboard_sender=send,
                         text_sender=lambda text: actions.append(("text", text)) or True)
        result = registry.get("browser.address").handler(text="reddit.com", submit=True)
        self.assertTrue(result.ok, result.message)
        self.assertEqual(actions[0], ("keys", ["ctrl", "l"]))
        self.assertEqual(actions[1], ("keys", ["alt", "d"]))
        self.assertEqual(actions[2], ("text", "reddit.com"))
        self.assertEqual(actions[3], ("keys", ["enter"]))

    def test_browser_aliases_and_bare_sites_are_routed_deterministically(self):
        cases = {
            "открой Яндекс": ("app.open", "yandex_browser"),
            "открой сайт Яндекс": ("web.open_site", "https://ya.ru"),
            "открой reddit": ("web.open_site", "https://www.reddit.com"),
            "открой сайт mail.ru": ("web.open_site", "https://mail.ru"),
            "открой музыку": ("app.open", "yandex_music"),
        }
        for phrase, (name, target) in cases.items():
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                value = intent.slots.get("app") if name == "app.open" else intent.slots.get("url")
                self.assertEqual((intent.name, value), (name, target))

    def test_spoken_keyboard_chords_support_russian_letter_names(self):
        from jarvisai.agent.nlu import slots
        for phrase in ("нажми контрол шифт тэ", "нажми ctrl+shift+t", "нажми альт таб"):
            with self.subTest(phrase=phrase):
                found = slots.extract("keyboard.press", phrase)
                self.assertTrue(found.get("keys"), phrase)
        self.assertEqual(slots.extract("keyboard.press", "нажми контрол шифт тэ")["keys"],
                         ["ctrl", "shift", "t"])

    def test_default_browser_launches_blank_instead_of_named_site(self):
        opened = []
        registry = ToolRegistry()
        register_builtin(registry, opener=lambda url: opened.append(url) or True)
        result = registry.get("app.open").handler(name="browser")
        self.assertTrue(result.ok)
        self.assertEqual(opened, ["about:blank"])
        self.assertEqual(result.data.get("target"), "default_browser")

    def test_yandex_browser_is_launched_as_installed_app(self):
        opened, launched = [], []
        registry = ToolRegistry()
        register_builtin(registry, opener=lambda url: opened.append(url) or True,
                         app_launcher=lambda name: launched.append(name) or True)
        result = registry.get("app.open").handler(name="yandex_browser")
        self.assertTrue(result.ok)
        self.assertEqual(launched, ["yandex_browser"])
        self.assertEqual(opened, [])

    def test_address_and_keyboard_text_are_redacted_from_action_history(self):
        self.assertEqual(redact_args("browser.address", {"text": "private search"}), {"text": "<14 симв.>"})
        self.assertEqual(redact_args("keyboard.type", {"text": "secret"}), {"text": "<6 симв.>"})

    def test_browser_address_does_not_type_into_non_browser_window(self):
        actions = []
        registry = ToolRegistry()
        register_builtin(registry, browser_check=lambda: False,
                         keyboard_sender=lambda keys: actions.append(("keys", keys)) or True,
                         text_sender=lambda text: actions.append(("text", text)) or True)
        result = registry.get("browser.address").handler(text="do not send")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_found")
        self.assertEqual(actions, [])

    def test_end_to_end_core_routes_spotify_and_browser_text(self):
        opened = []
        sent = []
        registry = ToolRegistry()
        register_builtin(registry, opener=lambda url: opened.append(url) or True,
                         app_launcher=lambda _name: False, browser_check=lambda: True,
                         keyboard_sender=lambda keys: sent.append(("keys", keys)) or True,
                         text_sender=lambda text: sent.append(("text", text)) or True)
        core = JarvisCore(registry, lambda _req: Channel.UI, nlu=default_nlu())
        spotify = core.handle("открой Spotify")
        self.assertTrue(spotify.ok, spotify.text)
        self.assertEqual(spotify.intents[0].slots["app"], "spotify")
        self.assertEqual(opened[-1], "https://open.spotify.com/")
        browser = core.handle("в браузере напиши Python tutorial")
        self.assertTrue(browser.ok, browser.text)
        self.assertEqual(sent, [("keys", ["ctrl", "l"]), ("text", "Python tutorial")])


    def test_yandex_app_is_distinct_from_yandex_website(self):
        app = default_nlu().parse("открой Яндекс")[0]
        site = default_nlu().parse("открой сайт Яндекс")[0]
        self.assertEqual((app.name, app.slots.get("app")), ("app.open", "yandex_browser"))
        self.assertEqual((site.name, site.slots.get("url")), ("web.open_site", "https://ya.ru"))

    def test_arbitrary_hostname_routes_to_web_open_site(self):
        for phrase, expected in (("открой example.com", "https://example.com"),
                                 ("открой сайт docs.python.org", "https://docs.python.org"),
                                 ("open https://example.org/help", "https://example.org/help")):
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                self.assertEqual(intent.name, "web.open_site")
                self.assertEqual(intent.slots.get("url"), expected)

    def test_new_tab_tolerates_stt_grammar_errors(self):
        for phrase in ("открой новое вкладку", "открой новую вкладку", "открой вкладку", "создай новую вкладку",
                       "открой новый таб", "новую вкладку"):
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                self.assertEqual(intent.name, "browser.new_tab")

    def test_search_uses_active_browser_address_bar(self):
        actions = []
        registry = ToolRegistry()
        register_builtin(
            registry, opener=lambda url: actions.append(("open", url)) or True,
            browser_check=lambda: True,
            keyboard_sender=lambda keys: actions.append(("keys", keys)) or True,
            text_sender=lambda text: actions.append(("text", text)) or True,
        )
        result = registry.get("web.search").handler(query="cats and dogs", engine="google")
        self.assertTrue(result.ok)
        self.assertEqual(actions, [
            ("keys", ["ctrl", "l"]),
            ("text", "https://www.google.com/search?q=cats+and+dogs"),
            ("keys", ["enter"]),
        ])

    def test_screenshot_is_verified_and_response_contains_location(self):
        class FakeCapture:
            monitors = [{}, {"left": 0, "top": 0, "width": 1, "height": 1}]
            last_monitor = None
            def __enter__(self): return self
            def __exit__(self, *_args): return None
            def grab(self, monitor):
                FakeCapture.last_monitor = monitor
                return SimpleNamespace(rgb=b"\x00\x00\x00", size=(1, 1))
        mss_module = types.ModuleType("mss")
        tools_module = types.ModuleType("mss.tools")
        mss_module.mss = FakeCapture
        png = b"\x89PNG\r\n\x1a\n" + b"fake-png-data-payload-0123456789"
        tools_module.to_png = lambda _rgb, _size, output: Path(output).write_bytes(png)
        mss_module.tools = tools_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Desktop").mkdir()
            with patch.dict(sys.modules, {"mss": mss_module, "mss.tools": tools_module}):
                result = _capture_screenshot("screen", home=root)
            self.assertTrue(result.ok, result.message)
            saved = Path(result.data["path"])
            self.assertTrue(saved.is_file())
            self.assertEqual(saved.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(saved.parent, root / "Desktop" / "JarvisAI Screenshots")
            self.assertEqual(result.data["folder"], str(saved.parent))
            self.assertEqual(FakeCapture.last_monitor, {})  # virtual desktop, not only primary monitor
            reply = Responder().success(Intent("system.screenshot", {}, 1.0, "ru", "скриншот"), [result], "ru")
            self.assertIn(saved.name, reply)
            self.assertNotIn(str(saved.parent), reply)

    def test_start_apps_lookup_uses_display_name_aliases(self):
        from jarvisai.tools import builtin
        with patch.object(builtin, "_start_apps_index", return_value=(("Яндекс Музыка", "YandexMusic.App"),
                                                                        ("Epic Games Launcher", "EpicGames.App"))):
            self.assertEqual(_find_start_app_id("yandex_music"), "YandexMusic.App")
            self.assertEqual(_find_start_app_id("epicgames"), "EpicGames.App")

    def test_start_menu_lookup_finds_arbitrary_installed_app_shortcut(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "Programs"
            root.mkdir()
            shortcut = root / "Video Editor Pro.lnk"
            shortcut.write_bytes(b"fake shortcut")
            self.assertEqual(_find_start_menu_shortcut("Video Editor Pro", roots=[root]), shortcut)
            self.assertEqual(_find_start_menu_shortcut("video editor pro", roots=[root]), shortcut)

    def test_sendinput_uses_valid_union_and_accepts_browser_key_chords(self):
        class FakeUser32:
            def __init__(self): self.calls = []
            def SendInput(self, count, _array, size):
                self.calls.append((count, size))
                return count
        api = FakeUser32()
        with patch("jarvisai.tools.builtin.sys.platform", "win32"):
            self.assertTrue(_send_windows_keys(["ctrl", "shift", "t"], api=api))
            self.assertTrue(_send_windows_keys(["ctrl", "l"], api=api))
            self.assertTrue(_send_windows_text("Привет, browser", api=api))
        self.assertEqual(len(api.calls), 3)
        self.assertGreater(api.calls[0][1], 0)

    def test_sendinput_falls_back_to_keybd_event_and_releases_modifiers(self):
        class FakeUser32:
            def __init__(self): self.events = []
            def SendInput(self, count, _array, _size): return 0
            def keybd_event(self, code, _scan, flags, _extra): self.events.append((code, flags))
        api = FakeUser32()
        with patch("jarvisai.tools.builtin.sys.platform", "win32"):
            self.assertTrue(_send_windows_keys(["ctrl", "t"], api=api))
            self.assertTrue(_send_windows_keys(["ctrl", "shift", "t"], api=api))
            self.assertTrue(_send_windows_keys(["alt", "left"], api=api))
            self.assertTrue(_send_windows_keys(["ctrl", "plus"], api=api))
        self.assertIn((0x11, 0x0002), api.events)  # Ctrl key-up was sent
        self.assertIn((0x10, 0x0002), api.events)  # Shift key-up was sent


    def test_more_free_tools_are_registered(self):
        with tempfile.TemporaryDirectory() as td:
            screenshot_path = Path(td) / "screen.png"
            screenshot_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"fake-png-data-payload-0123456789")
            registry = ToolRegistry()
            register_builtin(registry, keyboard_sender=lambda _keys: True,
                             text_sender=lambda _text: True, browser_check=lambda: True,
                             volume_control=lambda _action, _value: ToolResult.success("ok"),
                             settings_opener=lambda _uri: True,
                             screenshotter=lambda region: ToolResult.success("saved", region=region,
                                                                             path=str(screenshot_path)))
            self._assert_registered_tools(registry)

    def _assert_registered_tools(self, registry):
        expected = {
            "browser.address", "keyboard.type", "keyboard.press", "files.open_folder",
            "system.open_settings", "system.screenshot", "volume.change", "volume.set",
            "volume.mute", "mouse.click", "mouse.scroll",
        }
        self.assertTrue(expected.issubset(set(registry.names())))
        self.assertTrue(registry.get("keyboard.type").handler(text="hello").ok)
        self.assertTrue(registry.get("keyboard.press").handler(keys=["ctrl", "l"]).ok)
        self.assertTrue(registry.get("system.open_settings").handler(page="sound").ok)
        self.assertTrue(registry.get("system.screenshot").handler(region="screen").ok)
        self.assertTrue(registry.get("volume.set").handler(level=50).ok)

    def test_screenshot_uses_configured_working_directory(self):
        class FakeCapture:
            monitors = [{}, {"left": 0, "top": 0, "width": 1, "height": 1}]
            def __enter__(self): return self
            def __exit__(self, *_args): return None
            def grab(self, monitor): return SimpleNamespace(rgb=b"\x00\x00\x00", size=(1, 1))
        mss_module = types.ModuleType("mss")
        tools_module = types.ModuleType("mss.tools")
        mss_module.mss = FakeCapture
        png = b"\x89PNG\r\n\x1a\n" + b"verified-test-png-payload-0123456789"
        tools_module.to_png = lambda _rgb, _size, output: Path(output).write_bytes(png)
        mss_module.tools = tools_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root / "My Work"
            work.mkdir()
            with patch.dict(sys.modules, {"mss": mss_module, "mss.tools": tools_module}):
                result = _capture_screenshot("screen", home=root,
                                             working_directory=lambda: work)
            self.assertTrue(result.ok, result.message)
            saved = Path(result.data["path"])
            self.assertEqual(saved.parent, work / "Screenshots")
            self.assertTrue(saved.is_file())
            self.assertEqual(result.data["folder"], str((work / "Screenshots").resolve()))

    def test_screenshot_settings_empty_keeps_desktop_fallback(self):
        class FakeCapture:
            monitors = [{}, {"left": 0, "top": 0, "width": 1, "height": 1}]
            def __enter__(self): return self
            def __exit__(self, *_args): return None
            def grab(self, monitor): return SimpleNamespace(rgb=b"\x00\x00\x00", size=(1, 1))
        mss_module = types.ModuleType("mss")
        tools_module = types.ModuleType("mss.tools")
        mss_module.mss = FakeCapture
        tools_module.to_png = lambda _rgb, _size, output: Path(output).write_bytes(
            b"\x89PNG\r\n\x1a\n" + b"desktop-fallback-png-payload-123456")
        mss_module.tools = tools_module
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "Desktop").mkdir()
            registry = ToolRegistry()
            register_builtin(registry, home=root, working_directory=lambda: None)
            with patch.dict(sys.modules, {"mss": mss_module, "mss.tools": tools_module}):
                result = registry.get("system.screenshot").handler(region="screen")
            self.assertTrue(result.ok, result.message)
            self.assertEqual(Path(result.data["path"]).parent, root / "Desktop" / "JarvisAI Screenshots")

    def test_registered_screenshot_handler_uses_settings_working_directory(self):
        class FakeCapture:
            monitors = [{}, {"left": 0, "top": 0, "width": 1, "height": 1}]
            def __enter__(self): return self
            def __exit__(self, *_args): return None
            def grab(self, monitor): return SimpleNamespace(rgb=b"\x00\x00\x00", size=(1, 1))
        mss_module = types.ModuleType("mss")
        tools_module = types.ModuleType("mss.tools")
        mss_module.mss = FakeCapture
        tools_module.to_png = lambda _rgb, _size, output: Path(output).write_bytes(
            b"\x89PNG\r\n\x1a\n" + b"registry-handler-png-payload-123456")
        mss_module.tools = tools_module
        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "Configured Work"
            work.mkdir()
            registry = ToolRegistry()
            register_builtin(registry, working_directory=lambda: work)
            with patch.dict(sys.modules, {"mss": mss_module, "mss.tools": tools_module}):
                result = registry.get("system.screenshot").handler(region="screen")
            self.assertTrue(result.ok, result.message)
            saved = Path(result.data["path"])
            self.assertEqual(saved.parent, work / "Screenshots")
            self.assertTrue(saved.is_file())

    def test_screenshot_voice_reply_does_not_read_full_path(self):
        result = ToolResult.success("saved", path=r"C:\Users\Art\Work\Screenshots\capture.png")
        text = Responder().success(Intent("system.screenshot", {}, 1.0, "ru", "скриншот"), [result], "ru")
        self.assertIn("capture.png", text)
        self.assertNotIn("C:\\Users", text)
        self.assertNotIn("\\Work\\", text)

    def test_file_search_voice_reply_uses_filename_not_full_path(self):
        result = ToolResult.success("found", paths=[r"C:\Users\Art\Work\budget.xlsx"])
        text = Responder().success(Intent("files.find", {}, 1.0, "ru", "найди файл"), [result], "ru")
        self.assertIn("budget.xlsx", text)
        self.assertNotIn("C:\\Users", text)

    def test_screenshot_handler_cannot_claim_success_without_real_path(self):
        registry = ToolRegistry()
        register_builtin(registry, screenshotter=lambda region: ToolResult.success("screenshot_saved", region=region))
        result = registry.get("system.screenshot").handler(region="screen")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "tool_error")

    def test_installed_app_name_matching_handles_stt_spelling(self):
        self.assertGreaterEqual(_app_match_score("стим", "Steam"), 0.99)
        self.assertGreaterEqual(_app_match_score("mincraft", "Minecraft Launcher"), 0.90)
        self.assertEqual(_app_match_score("word", "World of Warcraft"), 0.0)

    def test_start_apps_resolution_uses_installed_apps_index(self):
        with patch("jarvisai.tools.builtin._start_apps_index", return_value=(
            ("Minecraft Launcher", "Microsoft.MinecraftLauncher_8wekyb3d8bbwe!App"),
            ("Steam", "Steam.App"),
        )):
            self.assertEqual(_find_start_app_id("mincraft launcher"), "Microsoft.MinecraftLauncher_8wekyb3d8bbwe!App")
            self.assertEqual(_find_start_app_id("стим"), "Steam.App")

    def test_minecraft_launcher_uses_start_app_id_when_packaged(self):
        from jarvisai.tools import builtin
        calls = []
        with patch.object(builtin.sys, "platform", "win32"), \
             patch.dict("os.environ", {"LOCALAPPDATA": tempfile.gettempdir()}, clear=False):
            self.assertTrue(builtin._launch_windows_app(
                "minecraft_launcher", popen=lambda args, **_kw: calls.append(args),
                start_app_id=lambda _name: "Microsoft.MinecraftLauncher_8wekyb3d8bbwe!App"))
        self.assertEqual(calls, [["explorer.exe", "shell:AppsFolder\\Microsoft.MinecraftLauncher_8wekyb3d8bbwe!App"]])

    def test_minecraft_bedrock_uses_start_app_id_when_available(self):
        from jarvisai.tools import builtin
        calls = []
        with patch.object(builtin.sys, "platform", "win32"), \
             patch.dict("os.environ", {"LOCALAPPDATA": tempfile.gettempdir()}, clear=False):
            self.assertTrue(builtin._launch_windows_app(
                "minecraft", popen=lambda args, **_kw: calls.append(args),
                start_app_id=lambda name: "Minecraft.App" if name == "Minecraft" else None))
        self.assertEqual(calls, [["explorer.exe", "shell:AppsFolder\\Minecraft.App"]])

    def test_explicit_unknown_site_is_routed_as_website_not_app(self):
        intent = default_nlu().parse("открой сайт example portal")[0]
        self.assertEqual(intent.name, "web.open_site")
        self.assertEqual(intent.slots.get("site_name"), "example portal")

    def test_search_in_google_or_browser_removes_context_prefix(self):
        for phrase, expected in (("найди в google cats", "cats"),
                                 ("поищи в браузере python docs", "python docs"),
                                 ("search in the browser for rust tutorial", "rust tutorial")):
            with self.subTest(phrase=phrase):
                intent = default_nlu().parse(phrase)[0]
                self.assertEqual(intent.name, "web.search")
                self.assertEqual(intent.slots.get("query"), expected)


if __name__ == "__main__":
    unittest.main()
