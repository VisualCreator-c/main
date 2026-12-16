"""Stage 6.4E: обнаружение приложений, каталог, алиасы, безопасный запуск. Только моки (без реального Windows)."""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from jarvisai.apps import lnk
from jarvisai.apps.catalog import AppCatalog
from jarvisai.apps.discovery import (SRC_APP_PATHS, SRC_PACKAGED, SRC_START_COMMON, SRC_START_USER, SRC_UNINSTALL,
                                     AppEntry, DiscoveryReport, discover, valid_aumid)
from jarvisai.apps.launcher import AppLauncher, safe_exe_path
from jarvisai.apps.text import fold, phonetic_name, ru_stem

ROOT = Path(__file__).resolve().parents[1] / "src" / "jarvisai"


class FakeEnv:
    def __init__(self, shortcuts=None, files=(), app_paths=(), uninstall=(), packaged=(), boom=()):
        self.shortcuts = shortcuts or {}          # source -> {path: LinkInfo|None}
        self.files, self._app_paths, self._un, self._pkg, self.boom = set(files), list(app_paths), list(uninstall), list(packaged), boom

    def start_menu_roots(self):
        return [(s, Path(s)) for s in self.shortcuts]

    def walk_shortcuts(self, root):
        return [Path(p) for p in self.shortcuts[str(root)]]

    def read_link(self, path):
        for table in self.shortcuts.values():
            if str(path) in table:
                return table[str(path)]
        return None

    def isfile(self, path):
        return path in self.files

    def app_paths(self):
        if "app_paths" in self.boom:
            raise PermissionError("registry denied")
        return self._app_paths

    def uninstall_entries(self):
        return self._un

    def packaged_apps(self):
        return self._pkg


def L(target, args=""):
    return lnk.LinkInfo(target, args)


class TextTests(unittest.TestCase):
    def test_fold_and_stem(self):
        self.assertEqual(fold("  Ёлка_Pro.exe!! "), "елка pro")
        self.assertEqual(ru_stem("дискорда"), "дискорд")
        self.assertEqual(ru_stem("браузера"), "браузер")

    def test_cross_script_phonetics(self):
        for ru, en in (("дискорд", "discord"), ("обсидиан", "obsidian"), ("стим", "steam")):
            self.assertEqual(phonetic_name(ru), phonetic_name(en), ru)


class LnkTests(unittest.TestCase):
    def test_roundtrip(self):
        info = lnk.parse_lnk_bytes(lnk.build_lnk_bytes(r"C:\Apps\Foo\foo.exe", "--x 1", r"C:\Apps\Foo"))
        self.assertEqual((info.target, info.arguments, info.working_dir), (r"C:\Apps\Foo\foo.exe", "--x 1", r"C:\Apps\Foo"))

    def test_garbage_and_truncated_are_none_not_exceptions(self):
        good = lnk.build_lnk_bytes(r"C:\a.exe")
        for bad in (b"", b"junk", good[:10], good[:70], b"\x4c\x00\x00\x00" + b"\xff" * 80):
            self.assertIsNone(lnk.parse_lnk_bytes(bad))

    def test_missing_file(self):
        self.assertIsNone(lnk.parse_lnk("/nonexistent/x.lnk"))


class DiscoveryTests(unittest.TestCase):
    def test_start_menu_user_and_common(self):
        env = FakeEnv(
            shortcuts={SRC_START_USER: {r"U\Discord.lnk": L(r"C:\D\discord.exe")},
                       SRC_START_COMMON: {r"C\Steam.lnk": L(r"C:\S\steam.exe")}},
            files={r"C:\D\discord.exe", r"C:\S\steam.exe"})
        rep = discover(env)
        by = {e.name: e for e in rep.entries}
        self.assertEqual(by["Discord"].source, SRC_START_USER)
        self.assertEqual(by["Steam"].source, SRC_START_COMMON)
        self.assertEqual(by["Discord"].process_names, ("discord.exe",))

    def test_invalid_and_broken_shortcuts_skipped(self):
        env = FakeEnv(shortcuts={SRC_START_USER: {
            r"U\Bad.lnk": None, r"U\Gone.lnk": L(r"C:\gone\gone.exe"), r"U\Folder.lnk": L(r"C:\Docs"),
            r"U\Uninstall Foo.lnk": L(r"C:\f\unins.exe"), r"U\Ok.lnk": L(r"C:\ok.exe")}}, files={r"C:\ok.exe", r"C:\f\unins.exe"})
        rep = discover(env)
        self.assertEqual([e.name for e in rep.entries], ["Ok"])
        self.assertEqual(rep.skipped_broken, 2)                       # битый + удалённый
        self.assertTrue(any("invalid shortcut" in e for e in rep.errors))

    def test_shortcut_without_local_target_is_kept(self):
        rep = discover(FakeEnv(shortcuts={SRC_START_USER: {r"U\Store App.lnk": L(None)}}))
        self.assertEqual(rep.entries[0].kind, "shortcut")
        self.assertEqual(rep.entries[0].target, "")

    def test_app_paths_registered_and_packaged(self):
        env = FakeEnv(app_paths=[("tool.exe", r"C:\T\tool.exe"), ("ghost.exe", r"C:\nope.exe")],
                      uninstall=[{"DisplayName": "Cool Editor", "DisplayIcon": r'"C:\E\edit.exe",0'},
                                 {"DisplayName": "Cool Editor Runtime", "DisplayIcon": r"C:\E\rt.exe"},
                                 {"DisplayName": "Hidden", "DisplayIcon": r"C:\E\h.exe", "SystemComponent": "1"}],
                      packaged=[("Calculator", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"), ("Evil", "x & calc")],
                      files={r"C:\T\tool.exe", r"C:\E\edit.exe", r"C:\E\rt.exe", r"C:\E\h.exe"})
        rep = discover(env)
        src = {e.name: e.source for e in rep.entries}
        self.assertEqual(src, {"tool": SRC_APP_PATHS, "Cool Editor": SRC_UNINSTALL, "Calculator": SRC_PACKAGED})

    def test_failing_source_does_not_break_others(self):
        env = FakeEnv(shortcuts={SRC_START_USER: {r"U\A.lnk": L(r"C:\a.exe")}}, files={r"C:\a.exe"}, boom=("app_paths",))
        rep = discover(env)
        self.assertEqual([e.name for e in rep.entries], ["A"])
        self.assertTrue(any(e.startswith("app_paths") for e in rep.errors))

    def test_duplicates_across_sources_merge_to_start_menu(self):
        env = FakeEnv(shortcuts={SRC_START_USER: {r"U\Foo.lnk": L(r"C:\foo.exe")}},
                      app_paths=[("foo.exe", r"C:\foo.exe")], files={r"C:\foo.exe"})
        rep = discover(env)
        self.assertEqual(len(rep.entries), 1)
        self.assertEqual(rep.entries[0].source, SRC_START_USER)

    def test_aumid_validation(self):
        self.assertTrue(valid_aumid("Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"))
        for bad in ("", "no-bang", "a!b & calc", 'a!"b', "a!b|c", "a!b;c", "a!b\n"):
            self.assertFalse(valid_aumid(bad), bad)


def entry(name, kind="shortcut", target="", path=None, source=SRC_START_USER, aumid="", aliases=()):
    return AppEntry(app_id=f"id:{name}:{kind}", name=name, source=source, kind=kind,
                    path=path if path is not None else rf"C:\Menu\{name}.lnk", target=target, aumid=aumid, aliases=aliases)


def catalog_of(*entries, **kw):
    return AppCatalog(discover_fn=lambda: DiscoveryReport(entries=list(entries)), isfile=lambda p: True, **kw)


class CatalogTests(unittest.TestCase):
    def test_alias_resolution_ru_en_and_cases(self):
        cat = catalog_of(entry("Discord"), entry("Telegram Desktop"), entry("Obsidian"), entry("Steam"))
        for q, name in (("дискорд", "Discord"), ("в дискорде", "Discord"), ("DISCORD!!", "Discord"),
                        ("телеграм", "Telegram Desktop"), ("обсидиан", "Obsidian"), ("стим", "Steam")):
            r = cat.resolve(q)
            self.assertEqual((r.status, r.entry.name if r.entry else None), ("found", name), q)

    def test_curated_names_disambiguate_chrome(self):
        cat = catalog_of(entry("Google Chrome"), entry("Chrome Remote Desktop"))
        self.assertEqual(cat.resolve("chrome").status, "ambiguous")
        self.assertEqual(cat.resolve("chrome", ["Google Chrome"]).entry.name, "Google Chrome")

    def test_duplicates_are_ambiguous_with_candidates(self):
        cat = catalog_of(entry("Notepad++"), entry("Notepad++ Portable"), entry("Foo"))
        r = cat.resolve("notepad++ ")
        self.assertIn(r.status, ("found", "ambiguous"))
        cat2 = catalog_of(entry("Visual Studio 2019"), entry("Visual Studio 2022"))
        r2 = cat2.resolve("visual studio")
        self.assertEqual(r2.status, "ambiguous")
        self.assertEqual(sorted(r2.names), ["Visual Studio 2019", "Visual Studio 2022"])

    def test_exact_beats_longer_name(self):
        cat = catalog_of(entry("Minecraft"), entry("Minecraft Launcher"))
        self.assertEqual(cat.resolve("minecraft").entry.name, "Minecraft")
        self.assertEqual(cat.resolve("minecraft launcher").entry.name, "Minecraft Launcher")
        cat = catalog_of(entry("Notepad"), entry("Notepad++"))
        self.assertEqual(cat.resolve("notepad").entry.name, "Notepad")

    def test_unknown_and_empty(self):
        cat = catalog_of(entry("Discord"))
        for q in ("zzzzz", "", "   ", "!!!", "дис"):
            self.assertEqual(cat.resolve(q).status, "not_found", q)

    def test_refresh_detects_removed_and_new_apps(self):
        state = {"apps": [entry("Alpha"), entry("Beta")]}
        clock = {"t": 1000.0}
        cat = AppCatalog(discover_fn=lambda: DiscoveryReport(entries=list(state["apps"])), clock=lambda: clock["t"],
                         min_refresh_interval=30, isfile=lambda p: True)
        self.assertEqual(cat.resolve("beta").status, "found")
        state["apps"] = [entry("Alpha"), entry("Gamma")]
        self.assertFalse(cat.refresh())                             # слишком часто
        clock["t"] += 60
        self.assertTrue(cat.refresh())
        self.assertEqual(cat.resolve("beta").status, "not_found")
        self.assertEqual(cat.resolve("gamma").status, "found")

    def test_not_found_triggers_one_refresh_for_new_install(self):
        calls = []
        state = {"apps": [entry("Alpha")]}
        clock = {"t": 0.0}

        def disc():
            calls.append(1)
            return DiscoveryReport(entries=list(state["apps"]))
        cat = AppCatalog(discover_fn=disc, clock=lambda: clock["t"], min_refresh_interval=30, isfile=lambda p: True)
        cat.entries()
        state["apps"].append(entry("Newapp"))
        clock["t"] = 100
        self.assertEqual(cat.resolve("newapp").status, "found")
        self.assertEqual(len(calls), 2)

    def test_resolve_loaded_never_discovers_again(self):
        calls = []
        cat = AppCatalog(discover_fn=lambda: calls.append(1) or DiscoveryReport(entries=[entry("Alpha")]), isfile=lambda p: True)
        cat.entries()
        cat.resolve_loaded("zzz")
        cat.resolve_loaded("alpha")
        self.assertEqual(len(calls), 1)

    def test_cache_roundtrip_and_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "c.json"
            cat = catalog_of(entry("Alpha", target=r"C:\a.exe"), cache_path=path)
            cat.entries()
            self.assertTrue(path.exists())
            calls = []
            again = AppCatalog(discover_fn=lambda: calls.append(1) or DiscoveryReport(), cache_path=path, isfile=lambda p: True)
            self.assertEqual([e.name for e in again.entries()], ["Alpha"])
            self.assertEqual(calls, [])
            path.write_text("{not json", encoding="utf-8")
            broken = AppCatalog(discover_fn=lambda: calls.append(1) or DiscoveryReport(entries=[entry("Beta")]),
                                cache_path=path, isfile=lambda p: True)
            self.assertEqual([e.name for e in broken.entries()], ["Beta"])

    def test_discovery_exception_is_contained(self):
        def boom():
            raise RuntimeError("x")
        cat = AppCatalog(discover_fn=boom)
        self.assertEqual(cat.resolve("alpha").status, "not_found")


class Recorder:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if self.fail:
            raise self.fail


def make_launcher(entries, files=None, popen=None, startfile=None, runas=None, windows=True):
    cat = AppCatalog(discover_fn=lambda: DiscoveryReport(entries=list(entries)), isfile=lambda p: True)
    present = files if files is not None else None
    isfile = (lambda p: p in present) if present is not None else (lambda p: True)
    cat._isfile = isfile
    return AppLauncher(cat, popen=popen or Recorder(), startfile=startfile or (lambda p: None), runas=runas,
                       isfile=isfile, is_windows=lambda: windows), cat


class LauncherTests(unittest.TestCase):
    def test_exe_uses_argument_list_and_no_shell(self):
        rec = Recorder()
        e = entry("Tool", kind="exe", path=r"C:\T\tool.exe", source=SRC_APP_PATHS)
        launcher, _ = make_launcher([e], popen=rec)
        out = launcher.launch("tool")
        self.assertEqual(out.status, "launched")
        argv, kw = rec.calls[0]
        self.assertEqual(argv, [r"C:\T\tool.exe"])
        self.assertIsInstance(argv, list)
        self.assertFalse(kw.get("shell", False))

    def test_shortcut_launches_via_startfile_of_enumerated_lnk(self):
        started = []
        e = entry("Discord", path=r"C:\Menu\Discord.lnk", target=r"C:\D\discord.exe")
        launcher, _ = make_launcher([e], startfile=started.append)
        self.assertEqual(launcher.launch("дискорд").status, "launched")
        self.assertEqual(started, [r"C:\Menu\Discord.lnk"])

    def test_packaged_uses_explorer_appsfolder(self):
        rec = Recorder()
        e = entry("Calculator", kind="packaged", path="", aumid="Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", source=SRC_PACKAGED)
        launcher, _ = make_launcher([e], popen=rec)
        self.assertEqual(launcher.launch("calculator").status, "launched")
        self.assertEqual(rec.calls[0][0], ["explorer.exe", r"shell:AppsFolder\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"])

    def test_spoken_text_never_reaches_a_command(self):
        rec = Recorder()
        e = entry("Tool", kind="exe", path=r"C:\T\tool.exe", source=SRC_APP_PATHS)
        launcher, _ = make_launcher([e], popen=rec)
        out = launcher.launch("tool & calc.exe | del *")
        self.assertIn(out.status, ("not_found", "ambiguous"))
        self.assertEqual(rec.calls, [])

    def test_invalid_target_rejected(self):
        for path in ("tool.exe", r"C:\T\tool.bat", 'C:\\T\\"x".exe', r"C:\T\a|b.exe"):
            e = entry("Tool", kind="exe", path=path, source=SRC_APP_PATHS)
            rec = Recorder()
            launcher, _ = make_launcher([e], popen=rec)
            out = launcher.launch("tool")
            self.assertNotEqual(out.status, "launched", path)
            self.assertEqual(rec.calls, [])
        self.assertFalse(safe_exe_path(r"C:\x.exe", isfile=lambda p: False))

    def test_launch_failure_is_reported(self):
        e = entry("Tool", kind="exe", path=r"C:\T\tool.exe", source=SRC_APP_PATHS)
        launcher, _ = make_launcher([e], popen=Recorder(fail=PermissionError("denied")))
        out = launcher.launch("tool")
        self.assertEqual((out.status, out.code), ("failed", "launch_failed"))

    def test_uninstalled_app_reported_not_launched(self):
        e = entry("Tool", kind="exe", path=r"C:\T\tool.exe", source=SRC_APP_PATHS)
        rec = Recorder()
        launcher, cat = make_launcher([e], files=set(), popen=rec)
        launcher.catalog.entries()
        out = launcher.launch("tool")
        self.assertEqual((out.status, out.code), ("not_found", "app_removed"))
        self.assertEqual(rec.calls, [])

    def test_shortcut_whose_target_was_uninstalled_is_not_launched(self):
        started = []
        e = entry("Discord", path=r"C:\Menu\Discord.lnk", target=r"C:\D\discord.exe")
        launcher, cat = make_launcher([e], files={r"C:\Menu\Discord.lnk"}, startfile=started.append)
        out = launcher.launch("discord")
        self.assertEqual((out.status, out.code), ("not_found", "app_removed"))
        self.assertEqual(started, [])

    def test_ambiguous_returns_candidates(self):
        launcher, _ = make_launcher([entry("Visual Studio 2019"), entry("Visual Studio 2022")])
        out = launcher.launch("visual studio")
        self.assertEqual(out.status, "ambiguous")
        self.assertEqual(len(out.candidates), 2)

    def test_elevated_uses_runas_for_exe_only(self):
        ran = []
        e = entry("Tool", kind="exe", path=r"C:\T\tool.exe", source=SRC_APP_PATHS)
        launcher, _ = make_launcher([e], runas=lambda p: ran.append(p) or True)
        self.assertEqual(launcher.launch("tool", elevated=True).status, "launched")
        self.assertEqual(ran, [r"C:\T\tool.exe"])
        pk = entry("Calc", kind="packaged", path="", aumid="P.C_x!App", source=SRC_PACKAGED)
        l2, _ = make_launcher([pk])
        self.assertEqual(l2.launch("calc", elevated=True).code, "elevation_unsupported")

    def test_non_windows_does_not_launch(self):
        rec = Recorder()
        launcher, _ = make_launcher([entry("Tool", kind="exe", path=r"C:\T\tool.exe")], popen=rec, windows=False)
        self.assertEqual(launcher.launch("tool").status, "failed")
        self.assertEqual(rec.calls, [])


class SafetyStaticTests(unittest.TestCase):
    def test_no_shell_true_or_taskkill_in_new_code(self):
        import ast
        for pkg in ("apps", "winctl"):
            for f in (ROOT / pkg).glob("*.py"):
                tree = ast.parse(f.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Call):
                        for kw in node.keywords:
                            if kw.arg == "shell":
                                self.assertFalse(isinstance(kw.value, ast.Constant) and kw.value.value is True,
                                                 f"shell=True in {f.name}:{node.lineno}")
                        name = ast.unparse(node.func)
                        self.assertNotIn(name, ("os.system", "os.popen"), f.name)
                    if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 200:
                        self.assertNotRegex(node.value.lower(), r"taskkill|terminateprocess", f.name)

    def test_only_constant_powershell_command(self):
        src = (ROOT / "apps" / "discovery.py").read_text(encoding="utf-8")
        # Запуск PowerShell централизован в winproc: discovery не собирает командную строку сам,
        # а передаёт туда только константу _PS_COMMAND.
        self.assertEqual(len(re.findall(r"-Command", src)), 0)
        self.assertIn('_PS_COMMAND = "Get-StartApps', src)
        self.assertIn("run_powershell(self._runner, _PS_COMMAND", src)
        proc_src = (ROOT / "winproc.py").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r'"-Command"', proc_src)), 1)


if __name__ == "__main__":
    unittest.main()
