"""Stage 6.4E+6.4F: регрессионные тесты Windows-границ (инъекция, кодировки, известные папки, изоляция).

Все проверки детерминированы и работают на любой ОС: Windows-ветки включаются через ``platform=...`` /
``patch(sys.platform)`` и fake-объекты из tests/hermetic.py. Реальный PowerShell/Explorer — только в классе
``RealWindowsOptInTests`` (JARVISAI_TEST_REAL_WINDOWS=1 на win32).
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil   # реальный импорт ДО патчей sys.platform: иначе psutil, впервые импортированный при platform=win32, падает и ломает sys.modules для следующих тестов

from jarvisai import winproc
from jarvisai.apps.discovery import AppEntry, WindowsEnv
from jarvisai.apps.launcher import AppLauncher
from jarvisai.tools import builtin
from jarvisai.tools.builtin import (ToolRegistry, _activate_app_id, _capture_screenshot, _default_open_url,
                                    _default_power_scheduler, _default_volume_control, _gpu_specs, _read_start_apps,
                                    _reveal_in_explorer, _send_windows_keys, _send_windows_text, known_dir,
                                    register_builtin)
from jarvisai.voice.client import SubprocessTransport
from tests import hermetic
from tests._isolation import IsolatedHome
from tests.hermetic import FakePopen, FakeRunner, Raw, expect_violations

ROOT = Path(__file__).resolve().parents[1]
PS = "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"


def _load_qss_lint():
    spec = importlib.util.spec_from_file_location("qss_lint", ROOT / "scripts" / "qss_lint.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("qss_lint", module)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------------------------- guard
class HermeticGuardTests(unittest.TestCase):
    def test_guard_is_installed_for_the_suite(self):
        if hermetic.real_windows_enabled():
            self.skipTest("реальный Windows включён явно")
        self.assertTrue(winproc.guard_active())

    def test_default_boundaries_refuse_real_actions(self):
        if hermetic.real_windows_enabled():
            self.skipTest("реальный Windows включён явно")
        with expect_violations() as seen:
            with self.assertRaises(OSError):
                winproc.default_popen()(["notepad.exe"])
            result = winproc.run_captured(None, ["powershell.exe"])
            self.assertFalse(winproc.desktop_allowed("test-desktop"))
        self.assertFalse(result.ok)
        self.assertIn("HermeticViolation", result.error)
        self.assertEqual(len(seen), 3)

    def test_no_unexpected_guard_violations_so_far(self):
        """Любое нарушение, не объявленное через expect_violations, — реальная попытка побочного эффекта."""
        self.assertEqual(winproc.guard_violations(), [])

    def test_opt_in_flag_requires_real_windows(self):
        with patch.dict("os.environ", {hermetic.REAL_WINDOWS_FLAG: "1"}), patch.object(sys, "platform", "linux"):
            self.assertFalse(hermetic.real_windows_enabled())


# --------------------------------------------------------------------------------------------- A. runner DI
class WindowsEnvRunnerInjectionTests(unittest.TestCase):
    ROWS = [{"Name": "Блокнот", "AppID": "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"},
            {"Name": "Minecraft Launcher", "AppID": "Microsoft.4297127D64EC6_8wekyb3d8bbwe!Minecraft"}]

    def env(self, runner):
        return WindowsEnv(runner, platform="win32", powershell=PS)

    def test_injected_runner_is_used_and_cyrillic_is_preserved(self):
        runner = FakeRunner(Raw(0, json.dumps(self.ROWS, ensure_ascii=False).encode("utf-8")))
        apps = self.env(runner).packaged_apps()
        self.assertEqual(apps, [("Блокнот", self.ROWS[0]["AppID"]), ("Minecraft Launcher", self.ROWS[1]["AppID"])])
        self.assertEqual(len(runner.calls), 1)
        argv = runner.calls[0]
        self.assertEqual(argv[:4], [PS, "-NoProfile", "-NonInteractive", "-Command"])
        self.assertTrue(argv[4].startswith(winproc.PS_UTF8_PREFIX))
        self.assertIn("Get-StartApps", argv[4])

    def test_utf8_bom_output_is_decoded(self):
        raw = hermetic.powershell_stdout_utf8_bom(json.dumps(self.ROWS, ensure_ascii=False))
        self.assertEqual(len(self.env(FakeRunner(Raw(0, raw))).packaged_apps()), 2)

    def test_single_object_json_is_accepted(self):
        runner = FakeRunner(Raw(0, json.dumps(self.ROWS[0]).encode()))
        self.assertEqual(self.env(runner).packaged_apps(), [("Блокнот", self.ROWS[0]["AppID"])])

    def test_failures_yield_empty_list_without_secondary_exceptions(self):
        for response in (Raw(1, b"[]"), Raw(0, None), Raw(0, b""), Raw(0, b"not json"), Raw(None, b"[]"),
                         OSError("no powershell"), hermetic.timeout_error(), PermissionError("denied")):
            with self.subTest(response=repr(response)):
                self.assertEqual(self.env(FakeRunner(response)).packaged_apps(), [])

    def test_non_windows_never_calls_runner(self):
        runner = FakeRunner()
        env = WindowsEnv(runner, platform="linux", powershell=PS)
        self.assertEqual((env.packaged_apps(), env.app_paths(), env.uninstall_entries()), ([], [], []))
        self.assertEqual(runner.calls, [])

    def test_default_runner_is_resolved_at_call_time_and_guarded(self):
        if hermetic.real_windows_enabled():
            self.skipTest("реальный Windows включён явно")
        with expect_violations() as seen:
            self.assertEqual(WindowsEnv(platform="win32", powershell=PS).packaged_apps(), [])
        self.assertTrue(any("runner.run" in v for v in seen))

    def test_runner_default_is_not_bound_to_subprocess_at_import(self):
        import inspect
        for fn in (WindowsEnv.__init__, AppLauncher.__init__, _gpu_specs, _read_start_apps, _default_power_scheduler,
                   _capture_screenshot, builtin._launch_windows_app, builtin._launch_executable):
            for name, param in inspect.signature(fn).parameters.items():
                self.assertNotIn(param.default, (subprocess.Popen, subprocess.run), f"{fn.__qualname__}.{name}")

    def test_start_apps_index_helper_uses_runner(self):
        runner = FakeRunner(Raw(0, json.dumps(self.ROWS, ensure_ascii=False).encode()))
        rows = _read_start_apps(runner, platform_name="win32", powershell=PS)
        self.assertEqual(rows[0], ("Блокнот", self.ROWS[0]["AppID"]))
        self.assertEqual(_read_start_apps(FakeRunner(), platform_name="linux"), ())


# --------------------------------------------------------------------------------------------- B. encoding
class DecodeTests(unittest.TestCase):
    TEXT = "Привет, Jarvis! Блокнот → Notepad"

    def test_utf8_and_boms(self):
        self.assertEqual(winproc.decode_output(self.TEXT.encode("utf-8")), self.TEXT)
        self.assertEqual(winproc.decode_output(b"\xef\xbb\xbf" + self.TEXT.encode("utf-8")), self.TEXT)
        self.assertEqual(winproc.decode_output(self.TEXT.encode("utf-16")), self.TEXT)         # LE + BOM
        self.assertEqual(winproc.decode_output(b"\xff\xfe" + self.TEXT.encode("utf-16-le")), self.TEXT)

    def test_legacy_code_pages_decode_without_loss(self):
        text = "Привет, мир"
        self.assertEqual(winproc.decode_output(text.encode("cp1251")), text)
        self.assertEqual(winproc.decode_output(text.encode("cp866"), fallbacks=["cp866"]), text)

    def test_ambiguity_is_documented_first_candidate_wins(self):
        raw = "Привет".encode("cp866")
        self.assertEqual(winproc.decode_output(raw, fallbacks=["cp866", "cp1251"]), "Привет")
        self.assertNotEqual(winproc.decode_output(raw, fallbacks=["cp1251", "cp866"]), "Привет")

    def test_none_str_and_empty_are_safe_strings(self):
        self.assertEqual(winproc.decode_output(None), "")
        self.assertEqual(winproc.decode_output(b""), "")
        self.assertEqual(winproc.decode_output("уже строка"), "уже строка")
        self.assertEqual(winproc.decode_output("\ufeffтекст"), "текст")

    def test_undecodable_bytes_become_visible_replacement_not_silent_loss(self):
        text, enc, lossy = winproc.decode_output_ex(b"ok \xff\xfe\xfa bad", fallbacks=[])
        self.assertTrue(lossy)
        self.assertIn("\ufffd", text)
        self.assertTrue(text.startswith("ok "))
        self.assertTrue(text.endswith(" bad"))

    def test_unknown_fallback_codec_is_skipped(self):
        self.assertEqual(winproc.decode_output("Привет".encode("cp1251"), fallbacks=["no-such-codec", "cp1251"]),
                         "Привет")


class RunCapturedTests(unittest.TestCase):
    def test_success_contract(self):
        done = winproc.run_captured(FakeRunner(Raw(0, "Привет".encode("utf-8"), b"")), ["x"], timeout=3)
        self.assertEqual((done.returncode, done.stdout, done.stderr, done.ok), (0, "Привет", "", True))

    def test_no_output_gives_empty_strings_not_none(self):
        done = winproc.run_captured(FakeRunner(Raw(0, None, None)), ["x"])
        self.assertEqual((done.stdout, done.stderr), ("", ""))
        self.assertEqual(done.stdout.strip(), "")                # раньше: None.strip() → AttributeError

    def test_timeout_and_oserror_are_explicit(self):
        timed = winproc.run_captured(FakeRunner(hermetic.timeout_error()), ["x"])
        self.assertTrue(timed.timed_out and not timed.ok)
        failed = winproc.run_captured(FakeRunner(FileNotFoundError("nope")), ["x"])
        self.assertIn("FileNotFoundError", failed.error)
        self.assertEqual(failed.returncode, -1)
        self.assertFalse(failed.ok)

    def test_nonzero_exit_is_not_ok_but_keeps_decoded_output(self):
        done = winproc.run_captured(FakeRunner(Raw(2, b"", "Ошибка".encode("cp1251"))), ["x"])
        self.assertFalse(done.ok)
        self.assertEqual(done.stderr, "Ошибка")

    def test_lossy_flag_is_exposed(self):
        done = winproc.run_captured(FakeRunner(Raw(0, b"\xff\xfe\xfa")), ["x"], fallbacks=[])
        self.assertTrue(done.lossy)

    def test_real_runner_uses_bytes_mode_no_shell_and_call_time_flags(self):
        captured = {}

        def fake_run(argv, **kwargs):
            captured.update(kwargs, argv=argv)
            return subprocess.CompletedProcess(argv, 0, b"ok", b"")
        with patch.object(subprocess, "run", fake_run):
            winproc.RealRunner().run(["cmd.exe", "/c", "echo"], timeout=2)
        self.assertNotIn("text", captured)
        self.assertNotIn("universal_newlines", captured)
        self.assertIs(captured["shell"], False)
        self.assertTrue(captured["capture_output"])
        self.assertEqual(captured["timeout"], 2)

    def test_find_powershell_fallbacks(self):
        self.assertEqual(winproc.find_powershell(which=lambda n: "C:/x/pwsh.exe" if n == "pwsh.exe" else None),
                         "C:/x/pwsh.exe")
        env = {"SystemRoot": "D:\\Win"}
        found = winproc.find_powershell(which=lambda n: None, environ=env,
                                        isfile=lambda p: "Sysnative" in p)
        self.assertIn("Sysnative", found)
        self.assertIsNone(winproc.find_powershell(which=lambda n: None, environ=env, isfile=lambda p: False))

    def test_run_powershell_reports_missing_powershell(self):
        with patch.object(winproc, "find_powershell", return_value=None):
            done = winproc.run_powershell(FakeRunner(), "Get-Date")
        self.assertEqual(done.error, "PowerShellNotFound")

    def test_parse_json_rows(self):
        self.assertEqual(winproc.parse_json_rows('\ufeff{"a": 1}'), [{"a": 1}])
        self.assertEqual(winproc.parse_json_rows('[{"a": 1}, 5, "x"]'), [{"a": 1}])
        self.assertEqual(winproc.parse_json_rows(None), [])
        self.assertEqual(winproc.parse_json_rows("{oops"), [])
        self.assertEqual(winproc.parse_json_rows("42"), [])


# --------------------------------------------------------------------------------------------- C. known folders
class KnownDirTests(unittest.TestCase):
    def test_resolver_takes_precedence(self):
        with tempfile.TemporaryDirectory() as td:
            home, forced = Path(td) / "home", Path(td) / "forced"
            (home / "Desktop").mkdir(parents=True)
            self.assertEqual(known_dir("desktop", home, resolver=lambda n: forced), forced)

    def test_explicit_home_never_queries_windows_api(self):
        with tempfile.TemporaryDirectory() as td, \
                patch.object(builtin, "_windows_known_folder", side_effect=AssertionError("real API called")):
            home = Path(td)
            self.assertEqual(known_dir("desktop", home), home / "Desktop")
            (home / "Рабочий стол").mkdir()
            self.assertEqual(known_dir("desktop", home), home / "Рабочий стол")

    def test_localized_and_onedrive_names(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / "OneDrive" / "Документы").mkdir(parents=True)
            self.assertEqual(known_dir("documents", home), home / "OneDrive" / "Документы")

    def test_production_without_home_uses_shell_resolution(self):
        real = Path("C:/Users/Test/OneDrive/Desktop")
        with patch.object(builtin, "_windows_known_folder", return_value=real) as api:
            self.assertEqual(known_dir("desktop"), real)
        api.assert_called_once_with("desktop")

    def test_known_folder_api_is_guarded_in_tests(self):
        if hermetic.real_windows_enabled():
            self.skipTest("реальный Windows включён явно")
        with patch.object(builtin.sys, "platform", "win32"), expect_violations() as seen:
            self.assertIsNone(builtin._windows_known_folder("desktop"))
        self.assertEqual(seen, ["SHGetKnownFolderPath(desktop)"])

    def test_unknown_name_is_returned_as_path(self):
        self.assertEqual(known_dir("some/dir", Path(".")), Path("some/dir"))

    def test_isolated_home_does_not_touch_real_folders(self):
        with IsolatedHome() as iso:
            shot = _capture_with_fake_mss(home=iso.path, reveal=lambda p: False)
            self.assertTrue(shot.ok, shot.message)
            self.assertEqual(Path(shot.data["path"]).parent, iso.path / "Desktop" / "JarvisAI Screenshots")


# --------------------------------------------------------------------------------------------- D. launcher
class LauncherInjectionTests(unittest.TestCase):
    AUMID = "Microsoft.4297127D64EC6_8wekyb3d8bbwe!Minecraft"

    def test_packaged_entry_goes_through_injected_popen_without_shell(self):
        popen = FakePopen()
        launcher = AppLauncher(catalog=None, popen=popen, is_windows=lambda: True)
        entry = AppEntry("pkg:mc", "Minecraft Launcher", "packaged", "packaged", aumid=self.AUMID)
        out = launcher.launch_entry(entry)
        self.assertEqual(out.status, "launched")
        self.assertEqual(popen.argvs, [["explorer.exe", f"shell:AppsFolder\\{self.AUMID}"]])
        self.assertNotIn("shell", popen.calls[0][1])

    def test_invalid_aumid_is_rejected_before_spawn(self):
        popen = FakePopen()
        launcher = AppLauncher(catalog=None, popen=popen, is_windows=lambda: True)
        bad = AppEntry("pkg:x", "X", "packaged", "packaged", aumid="a b; calc.exe")
        self.assertEqual(launcher.launch_entry(bad).code, "invalid_target")
        self.assertEqual(popen.calls, [])

    def test_popen_failure_is_reported_not_raised(self):
        launcher = AppLauncher(catalog=None, popen=FakePopen(OSError("boom")), is_windows=lambda: True)
        out = launcher.launch_entry(AppEntry("pkg:mc", "MC", "packaged", "packaged", aumid=self.AUMID))
        self.assertEqual((out.status, out.code), ("failed", "launch_failed"))

    def test_default_popen_cannot_start_real_apps_in_tests(self):
        if hermetic.real_windows_enabled():
            self.skipTest("реальный Windows включён явно")
        launcher = AppLauncher(catalog=None, is_windows=lambda: True)                      # popen не внедрён
        with expect_violations() as seen:
            out = launcher.launch_entry(AppEntry("pkg:mc", "MC", "packaged", "packaged", aumid=self.AUMID))
        self.assertEqual(out.code, "launch_failed")
        self.assertTrue(seen and seen[0].startswith("popen("))

    def test_minecraft_start_app_id_branch_with_injection(self):
        popen = FakePopen()
        with patch.object(builtin.sys, "platform", "win32"), IsolatedHome():
            ok = builtin._launch_windows_app("minecraft", popen=popen,
                                             start_app_id=lambda n: self.AUMID if n == "Minecraft" else None)
        self.assertTrue(ok)
        self.assertEqual(popen.argvs, [["explorer.exe", f"shell:AppsFolder\\{self.AUMID}"]])

    def test_minecraft_launcher_exe_branch_uses_injected_popen(self):
        popen = FakePopen()
        with IsolatedHome() as iso, patch.object(builtin.sys, "platform", "win32"):
            exe = iso.path / "AppData" / "Local" / "Programs" / "Minecraft Launcher" / "MinecraftLauncher.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"stub")
            self.assertTrue(builtin._launch_windows_app("minecraft_launcher", popen=popen))
        self.assertEqual(popen.argvs, [[str(exe)]])

    def test_elevated_packaged_app_is_refused(self):
        popen = FakePopen()
        with patch.object(builtin.sys, "platform", "win32"), IsolatedHome(), \
                patch.object(builtin.shutil, "which", return_value=None), \
                patch.object(builtin, "_find_registered_app_path", return_value=None), \
                patch.object(builtin, "_find_start_menu_shortcut", return_value=None), \
                patch.object(builtin, "_find_uninstall_app_exe", return_value=None):
            self.assertFalse(builtin._launch_windows_app("minecraft", elevated=True, popen=popen,
                                                         start_app_id=lambda n: self.AUMID))
        self.assertEqual(popen.calls, [])

    def test_activate_app_id_helper(self):
        popen = FakePopen()
        self.assertTrue(_activate_app_id("Steam.App", popen))
        self.assertFalse(_activate_app_id("Steam.App", FakePopen(OSError("x"))))

    def test_launch_modules_never_use_shell_true(self):
        import ast
        for rel in ("winproc.py", "apps/launcher.py", "tools/builtin.py"):
            tree = ast.parse((ROOT / "src" / "jarvisai" / rel).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.keyword) and node.arg == "shell":
                    self.assertFalse(isinstance(node.value, ast.Constant) and node.value.value is True, rel)


# --------------------------------------------------------------------------------------------- E. screenshot
def _capture_with_fake_mss(**kwargs):
    class FakeCapture:
        monitors = [{}, {"left": 0, "top": 0, "width": 1, "height": 1}]

        def __enter__(self): return self

        def __exit__(self, *_a): return None

        def grab(self, monitor): return SimpleNamespace(rgb=b"\x00\x00\x00", size=(1, 1))
    mss_module, tools_module = types.ModuleType("mss"), types.ModuleType("mss.tools")
    mss_module.mss = FakeCapture
    png = b"\x89PNG\r\n\x1a\n" + b"fake-png-data-payload-0123456789"
    tools_module.to_png = lambda _rgb, _size, output: Path(output).write_bytes(png)
    mss_module.tools = tools_module
    with patch.dict(sys.modules, {"mss": mss_module, "mss.tools": tools_module}):
        return _capture_screenshot("screen", **kwargs)


class ScreenshotRevealTests(unittest.TestCase):
    def test_reveal_callback_is_called_with_saved_path(self):
        seen: list[Path] = []
        with IsolatedHome() as iso:
            result = _capture_with_fake_mss(home=iso.path, reveal=lambda p: seen.append(p) or True)
            self.assertTrue(result.ok, result.message)
            self.assertTrue(result.data["revealed"])
            self.assertEqual(seen, [Path(result.data["path"])])
            self.assertTrue(Path(result.data["path"]).is_file())

    def test_creation_succeeds_even_if_reveal_fails_or_raises(self):
        with IsolatedHome() as iso:
            for reveal in (lambda p: False, lambda p: (_ for _ in ()).throw(OSError("explorer"))):
                result = _capture_with_fake_mss(home=iso.path, reveal=reveal)
                self.assertTrue(result.ok)
                self.assertFalse(result.data["revealed"])

    def test_default_reveal_does_not_launch_explorer_in_tests(self):
        if hermetic.real_windows_enabled():
            self.skipTest("реальный Windows включён явно")
        with IsolatedHome() as iso, patch.object(builtin.sys, "platform", "win32"), expect_violations() as seen:
            result = _capture_with_fake_mss(home=iso.path)
        self.assertTrue(result.ok)
        self.assertFalse(result.data["revealed"])
        self.assertTrue(seen and seen[0].startswith("popen("))

    def test_reveal_in_explorer_windows_path_uses_injected_popen_and_reaps(self):
        """Платформа задана явно (win32), реальный Explorer не запускается ни на каком хосте."""
        popen = FakePopen()
        shot = Path("C:/s/shot.png")
        with patch.object(builtin.sys, "platform", "win32"):
            self.assertTrue(_reveal_in_explorer(shot, popen))
        self.assertEqual(popen.argvs, [["explorer.exe", f"/select,{shot}"]])
        self.assertEqual(popen.waited, [5])                                # дочерний процесс дождан (reaped)

    def test_reveal_in_explorer_windows_launch_failure_returns_false(self):
        with patch.object(builtin.sys, "platform", "win32"):
            self.assertFalse(_reveal_in_explorer(Path("x.png"), FakePopen(OSError("x"))))

    def test_reveal_in_explorer_non_windows_never_spawns(self):
        """Не-Windows задаётся явно, а не берётся от хоста (на реальном Windows этот тест тоже проверяет ветку)."""
        popen = FakePopen()
        with patch.object(builtin.sys, "platform", "linux"):
            self.assertFalse(_reveal_in_explorer(Path("x.png"), popen))
        self.assertEqual(popen.calls, [])

    def test_registered_tool_passes_reveal(self):
        seen = []
        with IsolatedHome() as iso:
            reg = ToolRegistry()
            register_builtin(reg, home=iso.path, screenshot_reveal=lambda p: seen.append(p) or True)
            with patch.dict(sys.modules, _fake_mss_modules()):
                result = reg.get("system.screenshot").handler()
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(seen), 1)


def _fake_mss_modules():
    class FakeCapture:
        monitors = [{}, {"left": 0, "top": 0, "width": 1, "height": 1}]
        def __enter__(self): return self
        def __exit__(self, *_a): return None
        def grab(self, monitor): return SimpleNamespace(rgb=b"\x00\x00\x00", size=(1, 1))
    mss_module, tools_module = types.ModuleType("mss"), types.ModuleType("mss.tools")
    mss_module.mss = FakeCapture
    tools_module.to_png = lambda _r, _s, output: Path(output).write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 40)
    mss_module.tools = tools_module
    return {"mss": mss_module, "mss.tools": tools_module}


# --------------------------------------------------------------------------------------------- F. GPU
class GpuProbeTests(unittest.TestCase):
    def probe(self, rows, **kw):
        payload = json.dumps(rows, ensure_ascii=False).encode("utf-8")
        return _gpu_specs(FakeRunner(Raw(0, payload)), platform_name="win32", powershell=PS, **kw)

    def test_parses_name_and_vram(self):
        spec = self.probe([{"Name": "Test GPU ‑ 8 ГБ", "AdapterRAM": 8 * 2**30}])
        self.assertEqual(spec, {"gpu_name": "Test GPU ‑ 8 ГБ", "gpu_vram_gb": 8.0})

    def test_basic_adapters_are_skipped(self):
        spec = self.probe([{"Name": "Microsoft Basic Display Adapter"}, {"Name": "Real GPU", "AdapterRAM": None}])
        self.assertEqual(spec, {"gpu_name": "Real GPU"})

    def test_failures_are_empty(self):
        for response in (Raw(1, b"[]"), Raw(0, None), OSError("x"), hermetic.timeout_error(), Raw(0, b"junk")):
            self.assertEqual(_gpu_specs(FakeRunner(response), platform_name="win32", powershell=PS), {})
        self.assertEqual(_gpu_specs(FakeRunner(), platform_name="linux"), {})

    def test_system_info_uses_injected_probe(self):
        reg = ToolRegistry()
        register_builtin(reg, gpu_probe=lambda: {"gpu_name": "Fake GPU 9000", "gpu_vram_gb": 12.0})
        result = reg.get("system.info").handler(what="gpu")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data["gpu_name"], "Fake GPU 9000")
        empty = ToolRegistry()
        register_builtin(empty, gpu_probe=lambda: {})
        self.assertEqual(empty.get("system.info").handler(what="gpu").error_code, "not_supported")

    def test_system_info_is_deterministic_without_probe_injection_on_guarded_host(self):
        if hermetic.real_windows_enabled():
            self.skipTest("реальный Windows включён явно")
        with patch.object(builtin.sys, "platform", "win32"), patch.object(winproc, "find_powershell", return_value=PS), \
                expect_violations():
            self.assertEqual(_gpu_specs(), {})


# --------------------------------------------------------------------------------------------- G. desktop isolation
class DesktopIsolationTests(unittest.TestCase):
    def setUp(self):
        if hermetic.real_windows_enabled():
            self.skipTest("реальный Windows включён явно")

    def test_send_text_and_keys_without_api_are_blocked(self):
        with patch.object(builtin.sys, "platform", "win32"), expect_violations() as seen:
            self.assertFalse(_send_windows_text("не печатать в активное окно"))
            self.assertFalse(_send_windows_keys(["ctrl", "v"]))
        self.assertEqual(seen, ["send_text", "send_keys"])

    def test_send_text_with_injected_api_still_works(self):
        class FakeUser32:
            calls = 0
            def SendInput(self, count, _array, _size):
                FakeUser32.calls += count
                return count
        with patch.object(builtin.sys, "platform", "win32"):
            self.assertTrue(_send_windows_text("Привет", api=FakeUser32()))
        self.assertGreater(FakeUser32.calls, 0)

    def test_default_url_opener_does_not_launch_browser(self):
        with patch("webbrowser.open", side_effect=AssertionError("browser launched")), expect_violations() as seen:
            self.assertFalse(_default_open_url("https://example.com"))
        self.assertEqual(seen, ["webbrowser.open(https://example.com)"])
        reg = ToolRegistry()
        register_builtin(reg)                                              # opener не внедрён
        with patch("webbrowser.open", side_effect=AssertionError("browser launched")), expect_violations():
            self.assertFalse(reg.get("web.open_url").handler(url="https://example.com").ok)

    def test_power_volume_and_window_actions_are_blocked(self):
        with patch.object(builtin.sys, "platform", "win32"), expect_violations() as seen:
            self.assertEqual(_default_power_scheduler("lock").error_code, "not_supported")
            self.assertEqual(_default_power_scheduler("sleep").error_code, "not_supported")
            self.assertEqual(_default_volume_control("set", 10).error_code, "not_supported")
            self.assertEqual(builtin._window_action("minimize_all").error_code, "not_supported")
            self.assertFalse(builtin._start_windows_uri("ms-settings:"))
        self.assertEqual(len(seen), 5)

    def test_shutdown_goes_through_runner_not_real_process(self):
        with IsolatedHome() as iso, patch.object(builtin.sys, "platform", "win32"):
            exe = iso.path / "System32" / "shutdown.exe"
            exe.parent.mkdir()
            exe.write_bytes(b"stub")
            with patch.dict("os.environ", {"SystemRoot": str(iso.path)}):
                ok = _default_power_scheduler("shutdown", FakeRunner(Raw(0)))
                fail = _default_power_scheduler("restart", FakeRunner(Raw(1, b"", "Отказано в доступе".encode("cp866"))))
                with expect_violations() as seen:
                    blocked = _default_power_scheduler("restart")            # без runner → guard
        self.assertTrue(ok.ok)
        self.assertFalse(fail.ok)
        self.assertFalse(blocked.ok)
        self.assertTrue(seen)

    def test_close_app_default_api_is_blocked(self):
        fake_proc = SimpleNamespace(info={"pid": 4242, "name": "notepad.exe", "exe": None, "cmdline": []})
        with patch.object(builtin.sys, "platform", "win32"), \
                patch.object(psutil, "process_iter", return_value=[fake_proc]), expect_violations() as seen:
            result = builtin._close_named_app("notepad", None)        # процесс найден → доходит до Win32 API
        self.assertFalse(result.ok)                                    # реальный user32 не использован
        self.assertEqual(seen, ["close_named_app"])
        # окна ищутся и по заголовку, поэтому Win32 API запрашивается и без найденных процессов — тоже под guard
        with patch.object(builtin.sys, "platform", "win32"), patch.object(psutil, "process_iter", return_value=[]), \
                expect_violations() as seen2:
            self.assertFalse(builtin._close_named_app("notepad", None).ok)
        self.assertEqual(seen2, ["close_named_app"])

    def test_steam_uri_goes_through_injected_startfile_or_guard(self):
        calls = []
        with patch.object(builtin.sys, "platform", "win32"):
            self.assertTrue(builtin._launch_windows_app("steam", startfile=calls.append))
        self.assertEqual(calls, ["steam://open/main"])
        with patch.object(builtin.sys, "platform", "win32"), expect_violations() as seen, \
                patch.object(builtin.os, "startfile", side_effect=AssertionError("real startfile"), create=True), \
                IsolatedHome(), patch.object(builtin, "_find_start_app_id", return_value=None), \
                patch.object(builtin, "_find_registered_app_path", return_value=None), \
                patch.object(builtin, "_find_start_menu_shortcut", return_value=None), \
                patch.object(builtin, "_find_uninstall_app_exe", return_value=None), \
                patch.object(builtin.shutil, "which", return_value=None):
            builtin._launch_windows_app("steam")
        self.assertIn("startfile(steam://open/main)", seen)


# --------------------------------------------------------------------------------------------- I. voice worker cleanup
class _Stream:
    def __init__(self, fail_close: bool = False) -> None:
        self.closed, self.raw_closed, self.fail_close = False, False, fail_close
        self.raw = SimpleNamespace(close=self._raw_close)

    def close(self) -> None:
        if self.fail_close:
            raise BrokenPipeError("flush on dead pipe")
        self.closed = True

    def _raw_close(self) -> None:
        self.raw_closed = True


class _Proc:
    def __init__(self, *, hangs: bool = False, kill_error: BaseException | None = None,
                 stdin: _Stream | None = None) -> None:
        self.stdin, self.stdout = stdin or _Stream(), _Stream()
        self.hangs, self.kill_error = hangs, kill_error
        self.killed, self.waited = 0, 0
        self.returncode = None

    def wait(self, timeout: float | None = None) -> int:
        self.waited += 1
        if self.hangs and not self.killed:
            raise subprocess.TimeoutExpired("worker", timeout or 0)
        self.returncode = -9 if self.killed else 0
        return self.returncode

    def kill(self) -> None:
        self.killed += 1
        if self.kill_error:
            raise self.kill_error

    def poll(self):
        return self.returncode


class VoiceWorkerCleanupTests(unittest.TestCase):
    def transport(self, proc):
        t = SubprocessTransport(["unused"])
        t._proc = proc
        return t

    def test_stop_closes_stdin_and_reaps_graceful_exit(self):
        proc = _Proc()
        self.transport(proc).stop(1.0)
        self.assertTrue(proc.stdin.closed)
        self.assertEqual((proc.killed, proc.returncode), (0, 0))

    def test_stop_kills_and_reaps_hung_worker(self):
        proc = _Proc(hangs=True)
        self.transport(proc).stop(0.01)
        self.assertTrue(proc.stdin.closed)
        self.assertEqual(proc.killed, 1)
        self.assertEqual(proc.returncode, -9)                              # reaped (wait после kill)

    def test_stdin_is_released_even_when_close_raises_broken_pipe(self):
        proc = _Proc(hangs=True, stdin=_Stream(fail_close=True))
        self.transport(proc).stop(0.01)
        self.assertTrue(proc.stdin.raw_closed)                              # раньше дескриптор утекал
        self.assertEqual(proc.killed, 1)

    def test_stop_is_safe_when_process_already_exited_and_idempotent(self):
        proc = _Proc(hangs=True, kill_error=ProcessLookupError("gone"))
        t = self.transport(proc)
        t.stop(0.01)
        t.stop(0.01)
        self.assertTrue(proc.stdin.closed)
        SubprocessTransport(["unused"]).stop(0.01)                          # процесс не запускался

    def test_write_to_closed_stdin_does_not_raise(self):
        class Closed:
            def write(self, _d): raise ValueError("write to closed file")
            def flush(self): pass
        proc = _Proc()
        proc.stdin = Closed()
        self.transport(proc).write(b"x\n")

    def test_real_child_process_is_reaped_and_streams_closed(self):
        code = "import sys\nsys.stdin.read()\n"                               # завершается по EOF stdin
        t = SubprocessTransport([sys.executable, "-c", code])
        exits: list[int] = []
        t.start(lambda _l: None, exits.append)
        proc = t._proc
        self.assertTrue(t.running())
        t.stop(5.0)
        self.assertIsNotNone(proc.returncode)
        self.assertFalse(t.running())
        for _ in range(100):
            if exits and proc.stdin.closed and proc.stdout.closed:
                break
            import time
            time.sleep(0.02)
        self.assertEqual(exits, [0])
        self.assertTrue(proc.stdin.closed and proc.stdout.closed)

    def test_real_stubborn_child_is_killed(self):
        code = "import time\nwhile True: time.sleep(0.1)\n"                   # игнорирует EOF
        t = SubprocessTransport([sys.executable, "-c", code])
        t.start(lambda _l: None, lambda _c: None)
        proc = t._proc
        t.stop(0.2)
        self.assertIsNotNone(proc.returncode)
        self.assertFalse(t.running())


# --------------------------------------------------------------------------------------------- H. QSS
class QssLintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lint = _load_qss_lint()

    BUGGY = '''
def build(w, color):
    w.setStyleSheet(
        f"QToolButton {{ background: transparent; color: {color};"
        " font-size: 14px; padding: 4px; }}")
'''
    FIXED = BUGGY.replace("padding: 4px; }}", "padding: 4px; }")

    def test_detects_second_part_not_fstring_with_double_braces(self):
        found = self.lint.lint_source(self.BUGGY, "buggy.py")
        self.assertTrue(found)
        self.assertTrue(any("}}" in msg or "'}'" in msg for _f, _l, msg in found))

    def test_accepts_correct_stylesheet(self):
        self.assertEqual(self.lint.lint_source(self.FIXED, "fixed.py"), [])

    def test_accepts_all_fstring_parts(self):
        src = 'def f(w, c):\n    w.setStyleSheet(f"A {{ color: {c};" f" margin: 0; }}")\n'
        self.assertEqual(self.lint.lint_source(src, "ok.py"), [])

    def test_detects_unclosed_and_nested_blocks(self):
        self.assertTrue(self.lint.problems_in("A { color: red;"))
        self.assertTrue(self.lint.problems_in("A { B { color: red; } }"))
        self.assertEqual(self.lint.problems_in("A { color: red; } B { margin: 0; }"), [])

    def test_ignores_non_qss_strings_like_regex(self):
        src = 'import re\nR = re.compile(r"import\\s+[\\w.{*,\\s]+(?:;|\\s+as\\s+\\w+)?")\n'
        self.assertEqual(self.lint.lint_source(src, "re.py"), [])

    def test_project_sources_are_clean_and_subscription_page_is_fixed(self):
        self.assertEqual(self.lint.main([str(ROOT / "src")]), 0)
        text = (ROOT / "src" / "jarvisai" / "ui" / "pages" / "subscription_page.py").read_text(encoding="utf-8")
        self.assertIn('" font-size: 14px; padding: 4px; }")', text)
        self.assertNotIn("padding: 4px; }}", text)


# --------------------------------------------------------------------------------------------- opt-in real Windows
@unittest.skipUnless(hermetic.real_windows_enabled(), "set JARVISAI_TEST_REAL_WINDOWS=1 on real Windows")
class RealWindowsOptInTests(unittest.TestCase):
    """Реальные PowerShell/GPU/папки. Не создают файлов, не открывают окон и не печатают в активное окно."""

    def test_powershell_roundtrips_cyrillic(self):
        done = winproc.run_powershell(None, "Write-Output 'Привет, Jarvis'", timeout=20)
        self.assertTrue(done.ok, done.error or done.stderr)
        self.assertEqual(done.stdout.strip(), "Привет, Jarvis")
        self.assertFalse(done.lossy)

    def test_real_known_folders_exist(self):
        self.assertTrue(known_dir("desktop").parent.exists())

    def test_start_apps_index_is_readable(self):
        self.assertIsInstance(_read_start_apps(), tuple)


if __name__ == "__main__":
    unittest.main()
