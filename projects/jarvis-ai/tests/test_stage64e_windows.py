"""Stage 6.4E: управление отдельными окнами. Моки Win32; реальный smoke-тест выполняется только на Windows."""
from __future__ import annotations

import random
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from jarvisai.agent.core import JarvisCore
from jarvisai.security.policy import Channel, PathPolicy
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.winctl.api import SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE, WindowApiError, WindowInfo
from jarvisai.winctl.manager import WindowManager
from jarvisai.winctl.matching import WindowTarget, match_windows


class FakeApi:
    def __init__(self, wins, *, enum_error=None, show_error=None, close_error=None, focus_result=True, ignore_close=False,
                 vanish_on_show=False):
        self.wins, self.log = list(wins), []
        self.enum_error, self.show_error, self.close_error = enum_error, show_error, close_error
        self.focus_result, self.ignore_close, self.vanish_on_show = focus_result, ignore_close, vanish_on_show

    def enum_windows(self):
        if self.enum_error:
            raise self.enum_error
        return list(self.wins)

    def get_info(self, hwnd):
        return next((w for w in self.wins if w.hwnd == hwnd), None)

    def is_window(self, hwnd):
        return self.get_info(hwnd) is not None

    def show(self, hwnd, cmd):
        if self.show_error:
            raise self.show_error
        self.log.append(("show", hwnd, cmd))
        if self.vanish_on_show:
            self.wins = [w for w in self.wins if w.hwnd != hwnd]
            return
        self.wins = [replace(w, minimized=cmd == SW_MINIMIZE, maximized=cmd == SW_MAXIMIZE) if w.hwnd == hwnd else w
                     for w in self.wins]

    def focus(self, hwnd):
        self.log.append(("focus", hwnd))
        if self.focus_result:
            self.wins = [replace(w, foreground=w.hwnd == hwnd,
                                 minimized=False if w.hwnd == hwnd else w.minimized) for w in self.wins]
        return self.focus_result

    def request_close(self, hwnd):
        if self.close_error:
            raise self.close_error
        self.log.append(("close", hwnd))
        if not self.ignore_close:
            self.wins = [w for w in self.wins if w.hwnd != hwnd]


def W(hwnd, title, process, z=0, **kw):
    return WindowInfo(hwnd, title, hwnd * 10, process, z_order=z, **kw)


def manager(api, **kw):
    return WindowManager(api, sleep=lambda s: None, default_browser=kw.pop("default_browser", lambda: ""), **kw)


class MatchingTests(unittest.TestCase):
    wins = [W(1, "Discord | #general", "discord.exe", 0), W(2, "Steam", "steam.exe", 1),
            W(3, "Minecraft Launcher", "minecraftlauncher.exe", 2), W(4, "Notes - Notepad", "notepad.exe", 3),
            W(5, "Other - Notepad", "notepad.exe", 4)]

    def test_process_match(self):
        m = match_windows(self.wins, WindowTarget("discord", frozenset({"discord.exe"})))
        self.assertEqual((m.status, m.window.hwnd), ("found", 1))

    def test_title_only_match(self):
        m = match_windows(self.wins, WindowTarget("steam"))
        self.assertEqual(m.window.hwnd, 2)

    def test_not_found_and_short_query_does_not_substring_match(self):
        self.assertEqual(match_windows(self.wins, WindowTarget("zzz")).status, "not_found")
        self.assertEqual(match_windows(self.wins, WindowTarget("st")).status, "not_found")

    def test_cyrillic_query_matches_latin_title(self):
        self.assertEqual(match_windows(self.wins, WindowTarget("дискорд")).window.hwnd, 1)

    def test_same_app_multiple_windows_prefers_foreground_then_topmost(self):
        procs = frozenset({"notepad.exe"})
        m = match_windows(self.wins, WindowTarget("notepad", procs))
        self.assertEqual((m.status, m.window.hwnd, m.reason), ("found", 4, "topmost"))
        wins = [replace(w, foreground=w.hwnd == 5) for w in self.wins]
        self.assertEqual(match_windows(wins, WindowTarget("notepad", procs)).window.hwnd, 5)

    def test_title_distinguishes_windows(self):
        m = match_windows(self.wins, WindowTarget("other", frozenset({"notepad.exe"})))
        self.assertEqual(m.window.hwnd, 5)

    def test_close_with_several_windows_is_ambiguous(self):
        m = match_windows(self.wins, WindowTarget("notepad", frozenset({"notepad.exe"})), for_close=True)
        self.assertEqual(m.status, "ambiguous")
        self.assertEqual(len(m.candidates), 2)

    def test_different_processes_are_ambiguous(self):
        wins = [W(1, "Chrome Remote Desktop", "crd.exe", 0), W(2, "Google Chrome", "chrome.exe", 1)]
        self.assertEqual(match_windows(wins, WindowTarget("chrome")).status, "ambiguous")

    def test_browser_category_uses_given_processes_only(self):
        wins = [W(1, "Docs - Edge", "msedge.exe", 0), W(2, "Mail - Chrome", "chrome.exe", 1), W(3, "Notes", "notepad.exe", 2)]
        t = WindowTarget("browser", frozenset({"chrome.exe"}), (), "browser")
        self.assertEqual(match_windows(wins, t).window.hwnd, 2)

    def test_never_matches_unrelated_window(self):
        wins = [W(1, "Calculator", "calculatorapp.exe")]
        self.assertEqual(match_windows(wins, WindowTarget("discord", frozenset({"discord.exe"}))).status, "not_found")

    def test_empty_titles_ignored(self):
        self.assertEqual(match_windows([W(1, "", "discord.exe")], WindowTarget("discord", frozenset({"discord.exe"}))).status,
                         "not_found")


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.wins = [W(1, "Discord | #general", "discord.exe", 0), W(2, "Steam", "steam.exe", 1, minimized=True),
                     W(3, "Minecraft Launcher", "minecraftlauncher.exe", 2), W(4, "Notes - Notepad", "notepad.exe", 3),
                     W(5, "Other - Notepad", "notepad.exe", 4)]

    def test_targets_from_canonical_ids(self):
        t = manager(FakeApi([])).build_target("minecraft_launcher")
        self.assertIn("minecraftlauncher.exe", t.process_names)

    def test_browser_target_uses_default_browser(self):
        t = manager(FakeApi([]), default_browser=lambda: "msedge.exe").build_target("browser")
        self.assertEqual((t.category, t.process_names), ("browser", frozenset({"msedge.exe"})))
        any_browser = manager(FakeApi([])).build_target("browser")
        self.assertIn("chrome.exe", any_browser.process_names)

    def test_minimize_maximize_restore_with_verification(self):
        api = FakeApi(self.wins)
        m = manager(api)
        r = m.act("minimize", "discord")
        self.assertEqual((r.ok, r.code), (True, "ok"))
        self.assertEqual(m.act("minimize", "discord").code, "already")
        self.assertEqual(m.act("restore", "discord").code, "ok")
        self.assertEqual(m.act("maximize", "discord").code, "ok")
        self.assertEqual(m.act("maximize", "discord").code, "already")
        self.assertEqual([c for c in api.log if c[0] == "show"],
                         [("show", 1, SW_MINIMIZE), ("show", 1, SW_RESTORE), ("show", 1, SW_MAXIMIZE)])

    def test_focus_ok_already_and_denied(self):
        api = FakeApi(self.wins)
        self.assertEqual(manager(api).act("focus", "steam").code, "ok")
        denied = manager(FakeApi(self.wins, focus_result=False)).act("focus", "steam")
        self.assertEqual((denied.ok, denied.code), (False, "focus_denied"))
        fg = [replace(w, foreground=w.hwnd == 1) for w in self.wins]
        self.assertEqual(manager(FakeApi(fg)).act("focus", "discord").code, "already")

    def test_close_is_graceful_request_only(self):
        api = FakeApi(self.wins)
        r = manager(api).act("close", "minecraft_launcher")
        self.assertEqual((r.ok, r.code), (True, "closed"))
        self.assertEqual(api.log, [("close", 3)])                    # ни ShowWindow, ни завершения процесса

    def test_close_not_confirmed_is_pending_not_closed(self):
        r = manager(FakeApi(self.wins, ignore_close=True)).act("close", "discord")
        self.assertEqual((r.ok, r.code), (False, "pending"))

    def test_close_ambiguous_returns_candidates(self):
        r = manager(FakeApi(self.wins)).act("close", "notepad")
        self.assertEqual((r.ok, r.code), (False, "ambiguous"))
        self.assertEqual(sorted(r.candidates), ["Notes - Notepad", "Other - Notepad"])

    def test_missing_window_and_empty_target(self):
        self.assertEqual(manager(FakeApi(self.wins)).act("minimize", "figma").code, "not_found")
        self.assertEqual(manager(FakeApi(self.wins)).act("minimize", "  ").code, "not_found")
        self.assertEqual(manager(FakeApi(self.wins)).act("explode", "steam").code, "bad_action")

    def test_window_disappears_during_operation(self):
        r = manager(FakeApi(self.wins, show_error=WindowApiError("gone"))).act("minimize", "discord")
        self.assertEqual((r.ok, r.code), (False, "gone"))
        r = manager(FakeApi(self.wins, vanish_on_show=True)).act("minimize", "discord")
        self.assertEqual((r.ok, r.code), (False, "gone"))

    def test_access_denied_and_api_failures_never_raise(self):
        r = manager(FakeApi(self.wins, close_error=WindowApiError("access_denied", "elevated"))).act("close", "discord")
        self.assertEqual((r.ok, r.code), (False, "access_denied"))
        r = manager(FakeApi(self.wins, enum_error=WindowApiError("api_error", "EnumWindows failed"))).act("focus", "discord")
        self.assertEqual((r.ok, r.code), (False, "api_error"))
        r = manager(FakeApi(self.wins, enum_error=OSError("boom"))).act("focus", "discord")
        self.assertEqual((r.ok, r.code), (False, "api_error"))

    def test_no_api_is_reported_unsupported(self):
        r = WindowManager(None).act("focus", "discord")
        self.assertEqual((r.ok, r.code), (False, "unsupported"))
        self.assertEqual(WindowManager(None).list_windows(), [])

    def test_list_windows_filters_by_target(self):
        m = manager(FakeApi(self.wins))
        self.assertEqual(len(m.list_windows()), 5)
        self.assertEqual({w.hwnd for w in m.list_windows("notepad")}, {4, 5})


def build_core(api, *, launcher=None):
    tmp = Path(tempfile.mkdtemp())
    reg = ToolRegistry()
    register_builtin(reg, opener=lambda u: True, home=tmp, search_roots=[tmp], policy=PathPolicy(protected=[], user_roots=[tmp]),
                     window_manager=manager(api), app_launcher=launcher)
    return JarvisCore(reg, lambda r: Channel.UI, history=None, rng=random.Random(1)), reg


class CoreFlowTests(unittest.TestCase):
    def setUp(self):
        self.api = FakeApi([W(1, "Discord | #general", "discord.exe", 0), W(2, "Steam", "steam.exe", 1),
                            W(3, "Minecraft Launcher", "minecraftlauncher.exe", 2), W(4, "Notes - Notepad", "notepad.exe", 3),
                            W(5, "Other - Notepad", "notepad.exe", 4)])
        self.core, self.reg = build_core(self.api)

    def test_russian_and_english_commands_reach_the_right_window(self):
        for phrase, expected in (("Сверни Discord", ("show", 1, SW_MINIMIZE)), ("Разверни окно Discord", ("show", 1, SW_MAXIMIZE)),
                                 ("Восстанови Discord", ("show", 1, SW_RESTORE)), ("Переключись на Steam", ("focus", 2)),
                                 ("Focus Steam", ("focus", 2)), ("Minimize Steam", ("show", 2, SW_MINIMIZE))):
            before = len(self.api.log)
            reply = self.core.handle(phrase)
            self.assertTrue(reply.ok, (phrase, reply.text))
            if len(self.api.log) == before:
                self.assertEqual(reply.results[-1].message, "already", phrase)
            else:
                self.assertEqual(self.api.log[before:][-1], expected, phrase)

    def test_close_window_command_is_graceful(self):
        reply = self.core.handle("Закрой окно Minecraft Launcher")
        self.assertTrue(reply.ok)
        self.assertEqual(self.api.log, [("close", 3)])

    def test_ambiguity_asks_and_answer_resolves(self):
        reply = self.core.handle("Закрой окно блокнот")
        self.assertTrue(reply.needs_input)
        self.assertIn("Notes - Notepad", reply.text)
        self.assertEqual(self.api.log, [])                           # ничего не закрыто «наугад»
        done = self.core.handle("Notes")
        self.assertTrue(done.ok, done.text)
        self.assertEqual(self.api.log, [("close", 4)])

    def test_missing_window_gives_short_honest_error(self):
        reply = self.core.handle("Сверни Obsidian")
        self.assertFalse(reply.ok)
        self.assertIn("Obsidian", reply.text)
        self.assertEqual(self.api.log, [])

    def test_window_list_tool(self):
        reply = self.core.handle("какие окна открыты")
        self.assertTrue(reply.ok)
        self.assertEqual(reply.results[0].data["count"], 5)

    def test_malformed_and_repeated_input_never_crash(self):
        for phrase in ("", "   ", "!!!", "сверни", "Сверни Сверни Сверни", "закрой окно " * 20, "\x00\x01"):
            self.core.handle(phrase)
        for _ in range(3):
            self.assertTrue(self.core.handle("Сверни Discord").ok)

    def test_tools_registered_once_with_manifests(self):
        names = list(self.reg.names())
        self.assertEqual(len(names), len(set(names)))
        for n in ("window.list", "window.minimize", "window.switch", "window.close"):
            self.assertIn(n, names)


class AppOpenAmbiguityTests(unittest.TestCase):
    def test_app_open_ambiguity_becomes_question_then_resolves(self):
        from jarvisai.tools import builtin
        opened = []

        def launcher(name):
            if name == "visual studio":
                raise builtin.AmbiguousApp(name, ("Visual Studio 2019", "Visual Studio 2022"))
            opened.append(name)
            return True
        core, _ = build_core(FakeApi([]), launcher=launcher)
        reply = core.handle("открой Visual Studio")
        self.assertTrue(reply.needs_input)
        self.assertIn("Visual Studio 2022", reply.text)
        self.assertEqual(opened, [])
        done = core.handle("Visual Studio 2022")
        self.assertTrue(done.ok, done.text)
        self.assertEqual(opened, ["visual studio 2022"])


@unittest.skipUnless(sys.platform == "win32", "real Win32 smoke test: Windows only")
class RealWin32Smoke(unittest.TestCase):
    def test_enumerate_returns_well_formed_windows(self):
        from jarvisai.winctl.api import Win32WindowApi
        wins = Win32WindowApi().enum_windows()                         # не зависит от конкретных приложений
        for w in wins:
            self.assertTrue(w.title)
            self.assertIsInstance(w.hwnd, int)

    def test_missing_hwnd_is_reported(self):
        from jarvisai.winctl.api import Win32WindowApi
        api = Win32WindowApi()
        self.assertFalse(api.is_window(0x7FFFFFF))
        with self.assertRaises(WindowApiError):
            api.request_close(0x7FFFFFF)


if __name__ == "__main__":
    unittest.main()
