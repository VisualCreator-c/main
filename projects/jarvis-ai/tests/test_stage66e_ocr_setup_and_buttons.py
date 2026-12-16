"""OCR provisioning scenarios (mocked system) and graphic-button bindings (synthetic images)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from jarvisai.ui_automation import visual_buttons as vb
from jarvisai.ui_automation.windows import WindowsUIAutomation
from jarvisai.vision import ocr_setup as ocr_setup_mod
from jarvisai.vision import visible_text as vt
from jarvisai.vision.ocr_setup import DiagnosticsStore, DownloadError, OcrBootstrap, OcrSetup, SetupPlan


class SetupBase(unittest.TestCase):
    """A fake machine: files decide which languages exist; every network call is recorded."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.managed = self.root / "managed" / "tessdata"
        self.system_data = self.root / "Program Files" / "tessdata"
        self.engine = None
        self.online = True
        self.downloads: list[str] = []
        self.runs: list[list[str]] = []
        self.winget = None
        self.selftest_ok = True
        patches = [
            patch.object(vt, "managed_tessdata_dir", lambda: self.managed),
            patch.object(vt, "_engine", lambda: self.engine),
            patch.object(vt, "_installed_languages", self._languages),
            patch.object(vt, "engine_default_tessdata", lambda exe: self.system_data),
            patch.dict(os.environ, {"TESSDATA_PREFIX": ""}),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        os.environ.pop("TESSDATA_PREFIX", None)
        self.store = DiagnosticsStore(self.root / "diag.json")
        self.now = 1_000_000.0

    def _languages(self, executable):
        found = set()
        for folder in (self.managed, self.system_data):
            if folder.is_dir():
                found |= {f.name[:-len(".traineddata")] for f in folder.glob("*.traineddata")}
        # Tesseract itself would use ONE folder: the managed one when present, else the default.
        used = self.managed if any(self.managed.glob("*.traineddata")) else self.system_data
        return tuple(l for l in ("eng", "rus") if (used / f"{l}.traineddata").exists())

    def fake_download(self, url, destination, **_):
        self.downloads.append(url)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"x" * 2000)

    def fake_run(self, command, **_):
        self.runs.append(command)
        if command and command[0] == "winget":
            self.engine = "C:/Program Files/Tesseract-OCR/tesseract.exe"
            self.system_data.mkdir(parents=True, exist_ok=True)
            (self.system_data / "eng.traineddata").write_bytes(b"e" * 2000)
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"")

    def make(self, **kw) -> OcrSetup:
        setup = OcrSetup(store=self.store, download=self.fake_download, online=lambda: self.online,
                         run=self.fake_run, which=lambda name: self.winget, clock=lambda: self.now, **kw)
        setup.selftest = lambda: ocr_setup_mod.SelfTestResult(self.selftest_ok, "ok" if self.selftest_ok else "no_words")
        return setup

    def install_languages(self, folder, *langs):
        folder.mkdir(parents=True, exist_ok=True)
        for lang in langs:
            (folder / f"{lang}.traineddata").write_bytes(b"d" * 2000)


class OcrSetupScenarioTests(SetupBase):
    def test_healthy_system_asks_nothing_and_changes_nothing(self):
        self.engine = "tesseract"
        self.install_languages(self.system_data, "eng", "rus")
        (self.system_data / "configs").mkdir()
        (self.system_data / "configs" / "tsv").write_text("tessedit_create_tsv 1\n", encoding="utf-8")
        asked = []
        result = self.make().run(lambda plan: asked.append(plan) or True)
        self.assertEqual(result.status, "ready")
        self.assertEqual((asked, self.downloads, self.runs), ([], [], []))
        saved = json.loads(self.store.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "ready")

    def test_clean_system_declined_is_remembered_and_not_repeated(self):
        asked = []
        setup = self.make()
        result = setup.run(lambda plan: asked.append(plan) or False)
        self.assertEqual(result.status, "declined")
        self.assertEqual((self.downloads, self.runs), ([], []))
        self.assertTrue(asked[0].install_engine)
        self.assertEqual(asked[0].download_languages, ("eng", "rus"))
        again = self.make().run(lambda plan: asked.append(plan) or True)          # next launch, same week
        self.assertEqual(again.status, "declined")
        self.assertEqual(len(asked), 1, "must not nag on every launch")
        self.now += 8 * 24 * 3600                                                   # quiet period over
        self.winget = None
        self.make().run(lambda plan: asked.append(plan) or False)
        self.assertEqual(len(asked), 2)

    def test_offline_keeps_application_working_and_asks_nothing(self):
        self.online = False
        asked = []
        result = self.make().run(lambda plan: asked.append(plan) or True)
        self.assertEqual(result.status, "offline")
        self.assertIn("Остальные функции", result.message)
        self.assertEqual((asked, self.downloads, self.runs), ([], [], []))

    def test_no_winget_gives_manual_instruction_not_silent_install(self):
        with patch.object(ocr_setup_mod.sys, "platform", "win32"):
            result = self.make().run(lambda plan: True)
        self.assertEqual(result.status, "needs_manual_engine")
        self.assertIn("github.com/UB-Mannheim", result.manual_url)
        self.assertEqual(self.runs, [])

    def test_full_clean_install_with_consent(self):
        self.winget = "winget"
        with patch.object(ocr_setup_mod.sys, "platform", "win32"):
            result = self.make().run(lambda plan: True)
        self.assertTrue(result.ok, result.message)
        command = self.runs[0]
        self.assertEqual(command[:4], ["winget", "install", "-e", "--id"])
        self.assertIn("--silent", command)
        self.assertNotIn("runas", " ".join(command).lower())
        # engine brought eng; rus must be downloaded, eng must not be downloaded again? both listed in plan:
        self.assertTrue(any(u.endswith("/rus.traineddata") for u in self.downloads))
        self.assertTrue(all(u.startswith("https://github.com/tesseract-ocr/") for u in self.downloads))

    def test_only_missing_language_is_downloaded(self):
        self.engine = "tesseract"
        self.install_languages(self.system_data, "eng")
        result = self.make().run(lambda plan: True)
        self.assertEqual([u.rsplit("/", 1)[1] for u in self.downloads], ["rus.traineddata"])
        self.assertTrue(result.ok, result.message)
        # eng was *copied* next to rus (one TESSDATA_PREFIX can only name one folder); original untouched.
        self.assertTrue((self.managed / "eng.traineddata").exists())
        self.assertTrue((self.system_data / "eng.traineddata").exists())

    def test_explicit_tessdata_prefix_is_the_repair_target(self):
        self.engine = "tesseract"
        custom = self.root / "custom" / "tessdata"
        self.install_languages(custom, "eng")
        self.install_languages(self.system_data, "eng", "rus")

        def actually_loaded(_exe):
            return tuple(lang for lang in ("eng", "rus") if (custom / f"{lang}.traineddata").exists())

        with patch.dict(os.environ, {"TESSDATA_PREFIX": str(custom)}), \
             patch.object(vt, "_installed_languages", side_effect=actually_loaded):
            self.assertEqual(vt.resolve_tessdata(self.engine), custom)
            result = self.make().run(lambda plan: True)
        self.assertTrue(result.ok, result.message)
        self.assertEqual([u.rsplit("/", 1)[1] for u in self.downloads], ["rus.traineddata"])
        self.assertTrue((custom / "rus.traineddata").is_file())
        self.assertFalse((self.managed / "rus.traineddata").exists())

    def test_corrupt_download_is_removed_and_reported(self):
        self.engine = "tesseract"
        self.install_languages(self.system_data, "eng")

        def corrupt(url, destination, **_):
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"junk")
            raise DownloadError("Файл слишком мал для языковой модели.")
        setup = self.make()
        setup._download = corrupt
        result = setup.run(lambda plan: True)
        self.assertEqual(result.status, "failed")
        self.assertIn("rus", result.message)

    def test_unloadable_model_file_is_deleted(self):
        self.engine = "tesseract"
        self.install_languages(self.system_data, "eng")
        original = self._languages
        # After download Tesseract still refuses rus (e.g. truncated model): languages stay incomplete.
        with patch.object(vt, "_installed_languages", lambda exe: ("eng",)):
            result = self.make().run(lambda plan: True)
        self.assertEqual(result.status, "failed")
        self.assertFalse((self.managed / "rus.traineddata").exists())

    def test_selftest_failure_is_not_reported_as_ready(self):
        self.engine = "tesseract"
        self.install_languages(self.system_data, "eng", "rus")
        self.selftest_ok = False
        result = self.make().run(None)
        self.assertEqual(result.status, "failed")
        self.assertIn("no_words", result.message)

    def test_missing_tsv_config_is_repaired_in_writable_folder_only(self):
        self.engine = "tesseract"
        self.install_languages(self.system_data, "eng", "rus")
        result = self.make().run(lambda plan: self.fail("no consent needed for a tiny local config file"))
        self.assertEqual(result.status, "repaired")
        self.assertEqual(vt.tsv_config_status(self.system_data), "ok")

    def test_damaged_tsv_config_is_backed_up(self):
        self.engine = "tesseract"
        self.install_languages(self.system_data, "eng", "rus")
        (self.system_data / "configs").mkdir()
        (self.system_data / "configs" / "tsv").write_text("oops", encoding="utf-8")
        self.make().run(None)
        self.assertEqual((self.system_data / "configs" / "tsv.bak").read_text(encoding="utf-8"), "oops")
        self.assertEqual(vt.tsv_config_status(self.system_data), "ok")

    def test_declined_user_can_force_repair_later(self):
        self.make().run(lambda plan: False)
        self.winget = None
        result = self.make().run(lambda plan: True, force=True)
        self.assertNotEqual(result.status, "declined")


class DownloadSafetyTests(unittest.TestCase):
    def test_only_trusted_https_hosts(self):
        for url in ("http://github.com/x", "https://evil.example/x", "https://github.com.evil.io/x",
                    "ftp://github.com/x", "file:///etc/passwd"):
            with self.subTest(url=url), self.assertRaises(DownloadError):
                ocr_setup_mod._validate_url(url)
        ocr_setup_mod._validate_url("https://github.com/tesseract-ocr/tessdata_fast/raw/main/rus.traineddata")

    def test_untrusted_url_never_touches_network_or_disk(self):
        with TemporaryDirectory() as folder, patch("urllib.request.OpenerDirector.open") as opener:
            with self.assertRaises(DownloadError):
                ocr_setup_mod.https_download("https://evil.example/a", Path(folder) / "a.bin")
            opener.assert_not_called()
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_diagnostics_survive_corruption(self):
        with TemporaryDirectory() as folder:
            store = DiagnosticsStore(Path(folder) / "d.json")
            store.path.write_text("{not json", encoding="utf-8")
            self.assertEqual(store.load(), {})
            store.update(status="ready")
            self.assertEqual(store.load()["status"], "ready")


class BootstrapTests(SetupBase):
    def test_runs_in_background_and_never_blocks_caller(self):
        release = threading.Event()
        asked = threading.Event()

        def consent(plan):
            asked.set()
            return release.wait(5)

        results = []
        boot = OcrBootstrap(consent, results.append, setup=self.make())
        started = time.monotonic()
        thread = boot.start()
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertTrue(asked.wait(2))
        self.assertTrue(thread.is_alive(), "waiting for the user happens off the calling thread")
        release.set()
        thread.join(5)
        self.assertEqual(len(results), 1)

    def test_internal_error_never_propagates(self):
        setup = self.make()
        setup.run = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
        results = []
        boot = OcrBootstrap(None, results.append, setup=setup)
        boot.start().join(5)
        self.assertEqual(results[0].status, "failed")

    def test_passive_notices_are_limited_to_once_a_day(self):
        boot = OcrBootstrap(None, None, setup=self.make())
        offline = ocr_setup_mod.SetupResult("offline", "x")
        self.assertTrue(boot.should_notify(offline))
        self.assertFalse(boot.should_notify(offline))
        self.assertFalse(boot.should_notify(ocr_setup_mod.SetupResult("ready", "ok")))


# ----------------------------------------------------------------------------- graphic buttons
def window_image(width=400, height=300, buttons=((300, 80),), radius=14, icon=True) -> np.ndarray:
    unit = max(1, round(radius / 14))                  # strokes scale with the layout, like real UIs
    """Grey window with round 'power' buttons and some unrelated shapes."""
    image = np.full((height, width), 40.0, dtype=np.float32)
    image[10:30, 10:200] = 200.0                       # a title-like bar
    yy, xx = np.mgrid[0:height, 0:width]
    for cx, cy in buttons:
        ring = (np.hypot(xx - cx, yy - cy) <= radius) & (np.hypot(xx - cx, yy - cy) >= radius - 3 * unit)
        image[ring] = 230.0
        if icon:
            image[cy - 9 * unit:cy - unit, cx - unit:cx + 2 * unit] = 230.0   # the power stroke
    return image


def to_rgb(gray: np.ndarray) -> bytes:
    return np.repeat(gray.astype(np.uint8)[:, :, None], 3, axis=2).tobytes()


class VisualButtonTests(unittest.TestCase):
    def binding(self, gray=None, label="Отключить"):
        gray = window_image() if gray is None else gray
        return vb.make_binding(label, "happ.exe", "Qt5QWindow", gray, (280, 60, 320, 100))

    def test_found_after_proportional_resize_and_shift(self):
        binding = self.binding()
        self.assertEqual(vb.locate(window_image(), binding).status, "found")
        scaled = window_image(800, 600, buttons=((600, 160),), radius=28)      # 2x layout
        match = vb.locate(scaled, binding)
        self.assertEqual(match.status, "found")
        self.assertAlmostEqual(match.center[0], 600, delta=25)
        self.assertAlmostEqual(match.center[1], 160, delta=25)
        self.assertEqual(vb.locate(window_image(buttons=((306, 85),)), binding).status, "found")

    def test_wrong_picture_or_missing_button_is_not_clicked(self):
        binding = self.binding()
        self.assertEqual(vb.locate(window_image(buttons=()), binding).status, "not_found")
        other = window_image(icon=False, radius=9)
        self.assertEqual(vb.locate(other, binding).status, "not_found")
        moved_far = window_image(buttons=((60, 240),))
        self.assertEqual(vb.locate(moved_far, binding).status, "not_found")

    def test_two_identical_buttons_are_ambiguous(self):
        binding = self.binding()
        self.assertEqual(vb.locate(window_image(buttons=((300, 80), (100, 200))), binding).status, "ambiguous")
        far = window_image(buttons=((300, 80), (300 - 40, 80)))
        self.assertEqual(vb.locate(far, binding).status, "ambiguous")

    def test_oversized_or_tiny_region_cannot_be_bound(self):
        gray = window_image()
        with self.assertRaises(ValueError):
            vb.make_binding("x", "a.exe", "", gray, (0, 0, 390, 290))
        with self.assertRaises(ValueError):
            vb.make_binding("x", "a.exe", "", gray, (10, 10, 12, 12))

    def test_store_roundtrip_replace_and_corruption(self):
        with TemporaryDirectory() as folder:
            store = vb.BindingStore(Path(folder) / "b.json")
            binding = self.binding()
            store.add(binding)
            store.add(binding)                                           # same key replaces
            self.assertEqual(len(store.all()), 1)
            self.assertEqual(len(store.find(" ОТКЛЮЧИТЬ ", "HAPP.EXE")), 1)
            self.assertEqual(store.find("Отключить", "other.exe"), [])
            store.path.write_text("{broken", encoding="utf-8")
            self.assertEqual(store.all(), [])
            self.assertTrue(store.path.with_suffix(".bak").exists())

    def test_global_scan_uses_bounded_resolution(self):
        image = np.zeros((500, 800), dtype=np.float32)
        reference = window_image()[65:95, 285:315]
        ref = vb.patch_of_crop(reference)
        original = vb._resample
        dimensions = []

        def capture_shape(gray, rows, cols):
            dimensions.append((rows, cols))
            return original(gray, rows, cols)

        with patch.object(vb, "_resample", side_effect=capture_shape):
            vb._look_alike_elsewhere(image, 8, 8, ref, float(ref.std()), 0.85, 280, 60)
        self.assertTrue(dimensions)
        self.assertLessEqual(max(max(shape) for shape in dimensions), 240)

    def test_window_change_detection(self):
        before = window_image()
        self.assertFalse(vb.window_changed(before, before + 0.4))
        after = before.copy()
        after[0:300, 150:400] = 120.0
        self.assertTrue(vb.window_changed(before, after))


class FakeControl:
    Name = "Happ"
    NativeWindowHandle = 777
    ControlTypeName = "WindowControl"
    AutomationId = ""
    IsOffscreen = False

    def GetChildren(self):
        return []


class FakeApi:
    def GetForegroundControl(self):
        return FakeControl()


class FakeScreen:
    def __init__(self, frames, *, covered=False, cursor=(150, 150)):
        self.frames, self.covered, self._cursor = list(frames), covered, cursor
        self.clicks: list[tuple[int, int]] = []
        self.index = 0

    def capture(self, hwnd):
        gray = self.frames[min(self.index, len(self.frames) - 1)]
        return SimpleNamespace(rgb=to_rgb(gray), size=(gray.shape[1], gray.shape[0]),
                               bounds=(100, 100, 100 + gray.shape[1], 100 + gray.shape[0])), ""

    def window_info(self, hwnd):
        return {"app_key": "happ.exe", "window_class": "Qt5QWindow"}

    def point_belongs_to(self, hwnd, x, y):
        return not self.covered

    def click(self, x, y):
        self.clicks.append((x, y))
        self.index = 1                      # the UI reacts to the click

    def cursor(self):
        return self._cursor

    def element_rect_at(self, point):
        return None

    def move_cursor(self, x, y):
        self._cursor = (x, y)


class ClickBoundTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = vb.BindingStore(Path(tmp.name) / "b.json")
        self.store.add(vb.make_binding("Отключить", "happ.exe", "Qt5QWindow", window_image(), (280, 60, 320, 100)))
        patcher = patch("jarvisai.ui_automation.windows.sys.platform", "win32")
        patcher.start()
        self.addCleanup(patcher.stop)

    def backend(self, screen):
        return WindowsUIAutomation(automation=FakeApi(), bindings=self.store, screen=screen,
                                   visual_text_reader=lambda hwnd, text: text == "DISCONNECTED" and screen.clicks != [])

    def changed(self):
        frame = window_image()
        frame[0:300, 100:260] = 120.0
        return frame

    def test_verify_binding_is_read_only(self):
        screen = FakeScreen([window_image()])
        result = self.backend(screen).verify_bound("Отключить")
        self.assertTrue(result.ok, result.message)
        self.assertFalse(result.data["clicked"])
        self.assertEqual(screen.clicks, [])

    def test_verify_missing_button_is_read_only_failure(self):
        screen = FakeScreen([window_image(buttons=())])
        result = self.backend(screen).verify_bound("Отключить")
        self.assertFalse(result.ok)
        self.assertEqual(screen.clicks, [])

    def test_click_verified_by_visual_change(self):
        screen = FakeScreen([window_image(), self.changed()])
        result = self.backend(screen).click_bound("Отключить")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(len(screen.clicks), 1)
        x, y = screen.clicks[0]
        self.assertAlmostEqual(x, 100 + 300, delta=14)       # window origin + button centre
        self.assertAlmostEqual(y, 100 + 80, delta=14)

    def test_click_without_any_state_change_is_unconfirmed(self):
        screen = FakeScreen([window_image(), window_image()])
        with patch("jarvisai.ui_automation.windows.time.sleep"), \
             patch("jarvisai.ui_automation.windows.time.monotonic", side_effect=[0, 0.1, 5, 5]):
            result = self.backend(screen).click_bound("Отключить")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "ui_unconfirmed")

    def test_expected_text_is_the_confirmation(self):
        import dataclasses
        self.store.add(dataclasses.replace(self.store.all()[0], expect_text="DISCONNECTED"))
        screen = FakeScreen([window_image(), window_image()])
        with patch("jarvisai.ui_automation.windows.time.sleep"):
            result = self.backend(screen).click_bound("Отключить")
        self.assertTrue(result.ok, result.message)

    def test_no_click_when_button_missing_or_covered_or_unbound(self):
        missing = FakeScreen([window_image(buttons=())])
        self.assertEqual(self.backend(missing).click_bound("Отключить").error_code, "not_found")
        covered = FakeScreen([window_image()], covered=True)
        self.assertEqual(self.backend(covered).click_bound("Отключить").error_code, "focus_denied")
        unbound = FakeScreen([window_image()])
        self.assertEqual(self.backend(unbound).click_bound("Неизвестная").error_code, "binding_missing")
        for screen in (missing, covered, unbound):
            self.assertEqual(screen.clicks, [])

    def test_ambiguous_picture_is_not_clicked(self):
        screen = FakeScreen([window_image(buttons=((300, 80), (260, 80)))])
        result = self.backend(screen).click_bound("Отключить")
        self.assertEqual(result.error_code, "ambiguous")
        self.assertEqual(screen.clicks, [])

    def test_binding_uses_unhovered_image_and_not_hover_appearance(self):
        """A real UI hover glow may disappear before the automation runs."""
        neutral = window_image()

        class HoverScreen(FakeScreen):
            def capture(self, hwnd):
                frame, reason = super().capture(hwnd)
                if self.index == 0 and abs(self._cursor[0] - 400) < 22 and abs(self._cursor[1] - 180) < 22:
                    altered = neutral.copy()
                    altered[58:103, 278:323] = 95.0  # simulated hover styling
                    return SimpleNamespace(rgb=to_rgb(altered), size=(400, 300),
                                           bounds=(100, 100, 500, 400)), reason
                return frame, reason

        with TemporaryDirectory() as folder:
            store = vb.BindingStore(Path(folder) / "hover.json")
            screen = HoverScreen([neutral, self.changed()], cursor=(400, 180))
            backend = WindowsUIAutomation(automation=FakeApi(), bindings=store, screen=screen)
            result = backend.bind_button("Отключить", "", delay=0.0)
            self.assertTrue(result.ok, result.message)
            # Cursor restored after safe capture, but the user leaves the
            # button before starting the scenario.
            self.assertEqual(screen.cursor(), (400, 180))
            screen.move_cursor(150, 150)
            click = backend.click_bound("Отключить")
            self.assertTrue(click.ok, click.message)
            self.assertEqual(len(screen.clicks), 1)

    def test_large_uia_parent_rectangle_is_not_saved_as_button(self):
        class BigPane(FakeScreen):
            def element_rect_at(self, point):
                return (110, 110, 480, 385)  # UIA parent container, not icon

        with TemporaryDirectory() as folder:
            store = vb.BindingStore(Path(folder) / "regions.json")
            screen = BigPane([window_image()], cursor=(400, 180))
            backend = WindowsUIAutomation(automation=FakeApi(), bindings=store, screen=screen)
            result = backend.bind_button("Отключить", "", delay=0.0)
            self.assertTrue(result.ok, result.message)
            rl, rt, rr, rb = store.all()[0].rect
            self.assertLess(rr - rl, 0.20)
            self.assertLess(rb - rt, 0.20)

    def test_bind_button_stores_binding_for_other_apps_too(self):
        with TemporaryDirectory() as folder:
            store = vb.BindingStore(Path(folder) / "b2.json")
            screen = FakeScreen([window_image()], cursor=(100 + 300, 100 + 80))
            backend = WindowsUIAutomation(automation=FakeApi(), bindings=store, screen=screen)
            result = backend.bind_button("Включить", "", delay=0.0)
            self.assertTrue(result.ok, result.message)
            self.assertEqual(store.all()[0].label, "включить")
            outside = FakeScreen([window_image()], cursor=(5, 5))
            result = WindowsUIAutomation(automation=FakeApi(), bindings=store, screen=outside).bind_button("X", "", delay=0.0)
            self.assertEqual(result.error_code, "invalid_args")


if __name__ == "__main__":
    unittest.main()
