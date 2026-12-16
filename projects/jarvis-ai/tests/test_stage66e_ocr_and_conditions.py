"""Stage 6.6D stability regressions: OCR languages/TSV, tri-state conditions, visible-text evidence."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import Risk, ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import Param, ToolRegistry, ToolSpec
from jarvisai.vision import visible_text as vt
from jarvisai.vision.tristate import Tri
from jarvisai.workflows import service as service_module
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore

HEADER = "List of available languages in \"C:\\Program Files\\Tesseract-OCR\\tessdata\" (3):"


class LanguageParsingTests(unittest.TestCase):
    """Regression: `language_data_missing` although eng and rus were installed."""

    def test_windows_crlf_output(self):
        text = f"{HEADER}\r\neng\r\nosd\r\nrus\r\n"
        self.assertEqual(vt.parse_installed_languages(text), ("eng", "rus"))
        # The previous implementation failed exactly here:
        import re
        self.assertIsNone(re.search(r"^eng$", text, flags=re.M))

    def test_line_ending_and_whitespace_variants(self):
        for sep in ("\n", "\r\n", "\r"):
            with self.subTest(sep=repr(sep)):
                self.assertEqual(vt.parse_installed_languages(sep.join([HEADER, "  eng ", "\trus\t"])), ("eng", "rus"))
        self.assertEqual(vt.parse_installed_languages("\ufeffeng\nRUS\n"), ("eng", "rus"))

    def test_bytes_with_bad_encoding_and_nulls(self):
        data = HEADER.encode("cp1251", "replace") + b"\r\neng\r\n\xff\xfe\r\nrus\r\n"
        self.assertEqual(vt.parse_installed_languages(data), ("eng", "rus"))
        self.assertEqual(vt.parse_installed_languages(b"e\x00n\x00g\x00"), ("eng",))

    def test_missing_and_lookalike_languages(self):
        self.assertEqual(vt.parse_installed_languages(f"{HEADER}\neng\nosd\n"), ("eng",))
        self.assertEqual(vt.parse_installed_languages("rus_old\nscript/Cyrillic\nenglish\n"), ())
        self.assertEqual(vt.parse_installed_languages(""), ())

    def test_installed_languages_reads_stdout_and_stderr(self):
        for out, err in ((b"eng\r\nrus\r\n", b""), (b"", b"eng\r\nrus\r\n")):
            run = Mock(return_value=SimpleNamespace(returncode=0, stdout=out, stderr=err))
            with patch.object(vt.subprocess, "run", run):
                self.assertEqual(vt._installed_languages("tesseract"), ("eng", "rus"))
        with patch.object(vt.subprocess, "run", return_value=SimpleNamespace(returncode=1, stdout=b"eng", stderr=b"")):
            self.assertEqual(vt._installed_languages("tesseract"), ())


class TsvTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "tessdata"
        (self.data / "configs").mkdir(parents=True)

    def test_status_values(self):
        self.assertEqual(vt.tsv_config_status(None), "missing")
        self.assertEqual(vt.tsv_config_status(self.data), "missing")
        (self.data / "configs" / "tsv").write_text("garbage", encoding="utf-8")
        self.assertEqual(vt.tsv_config_status(self.data), "invalid")
        (self.data / "configs" / "tsv").write_text("\ufefftessedit_create_tsv 1\r\n", encoding="utf-8")
        self.assertEqual(vt.tsv_config_status(self.data), "ok")
        (self.data / "configs" / "tsv").write_text("tessedit_create_tsv 0\n", encoding="utf-8")
        self.assertEqual(vt.tsv_config_status(self.data), "invalid")

    def test_missing_config_does_not_mean_zero_words(self):
        with patch.object(vt, "resolve_tessdata", return_value=self.data):
            self.assertEqual(vt._tsv_arguments("tesseract"), ["-c", "tessedit_create_tsv=1"])
            (self.data / "configs" / "tsv").write_text("tessedit_create_tsv 1\n", encoding="utf-8")
            self.assertEqual(vt._tsv_arguments("tesseract"), ["tsv"])

    def test_parse_tsv_quotes_and_crlf_and_low_confidence(self):
        raw = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\r\n"
               "5\t1\t1\t1\t1\t1\t0\t0\t5\t5\t90\t\"quoted\r\n"
               "5\t1\t1\t1\t1\t2\t0\t0\t5\t5\t88\tCONNECTED\r\n"
               "5\t1\t1\t1\t2\t1\t0\t0\t5\t5\t10\tnoise\r\n"
               "5\t1\t1\t1\t3\t1\t0\t0\t5\t5\t70\tServers\r\n")
        lines = vt.parse_tsv(raw.encode("utf-8"))
        self.assertEqual(list(lines), ['"quoted CONNECTED', "Servers"])
        self.assertEqual(lines.strong_words, 3)


@unittest.skipUnless(shutil.which("tesseract"), "Tesseract is not installed in this environment")
class RealTesseractTests(unittest.TestCase):
    def test_selftest_png_is_recognised_with_and_without_tsv_config(self):
        from jarvisai.vision import ocr_setup
        png = ocr_setup.render_selftest_png()
        self.assertTrue(png.startswith(b"\x89PNG"))
        with TemporaryDirectory() as folder:
            tessdata = Path(folder) / "tessdata"
            tessdata.mkdir()
            source = vt.engine_default_tessdata(vt._engine())
            shutil.copy(source / "eng.traineddata", tessdata)          # NO configs/tsv here
            with patch.dict(os.environ, {"TESSDATA_PREFIX": str(tessdata)}):
                self.assertEqual(vt.tsv_config_status(vt.resolve_tessdata(vt._engine())), "missing")
                words = vt._read_text(png, languages=("eng",), psm=6)
                self.assertIn("JARVIS", " ".join(words).upper())
                result = ocr_setup.OcrSetup(store=ocr_setup.DiagnosticsStore(Path(folder) / "d.json")).selftest()
                self.assertTrue(result.ok, result)
                self.assertTrue(result.tsv_format)


class EvidenceTests(unittest.TestCase):
    def test_status_words(self):
        f = vt._contains_status
        self.assertTrue(f(["CONNECTED"], "CONNECTED"))
        self.assertFalse(f(["DISCONNECTED"], "CONNECTED"))
        self.assertFalse(f(["Status: NOT CONNECTED"], "CONNECTED"))
        self.assertFalse(f(["не подключено"], "подключено"))
        self.assertFalse(f(["Неподключено"], "подключено"))
        self.assertIsNone(f(["CONNECTED", "DISCONNECTED"], "CONNECTED"))     # conflicting evidence
        self.assertIsNone(f([], "CONNECTED"))

    def test_near_miss(self):
        self.assertTrue(vt._near_miss(["CONNECTEO"], "CONNECTED"))
        self.assertFalse(vt._near_miss(["DISCONNECTED"], "CONNECTED"))
        self.assertFalse(vt._near_miss(["Servers", "Settings"], "CONNECTED"))


def lines_with(words: int, *texts: str) -> vt.OcrLines:
    result = vt.OcrLines(texts)
    result.strong_words = words
    return result


class ObservationTests(unittest.TestCase):
    def observe(self, reads, *, target="CONNECTED", foreground=123, iconic=False):
        gui = ModuleType("win32gui")
        gui.GetForegroundWindow = lambda: foreground
        gui.GetAncestor = lambda hwnd, kind: hwnd
        gui.IsIconic = lambda hwnd: iconic
        gui.GetWindowRect = lambda hwnd: (0, 0, 800, 500)
        shot = SimpleNamespace(rgb=b"RGB", size=(800, 500))
        context = Mock()
        grabs = Mock(return_value=shot)
        context.__enter__ = Mock(return_value=SimpleNamespace(grab=grabs))
        context.__exit__ = Mock(return_value=False)
        mss_module = ModuleType("mss")
        mss_module.mss = lambda: context
        tools = ModuleType("mss.tools")
        tools.to_png = lambda rgb, size: b"png"
        with patch.dict(sys.modules, {"win32gui": gui, "mss": mss_module, "mss.tools": tools}), \
             patch.object(vt.sys, "platform", "win32"), patch.object(vt, "_engine", return_value="tesseract"), \
             patch.object(vt, "_installed_languages", return_value=("eng",)), \
             patch.object(vt, "_upscale_rgb", return_value=b"up"), patch.object(vt, "_invert_rgb", return_value=b"inv"), \
             patch.object(vt, "_read_text", side_effect=list(reads) if len(reads) >= 6 else list(reads) * (6 if len(reads) == 1 else 2)):
            result = vt.observe_visible_text(123, target)
            self._last_grabs = grabs.call_count
            return result

    def test_positive(self):
        self.assertEqual(self.observe([lines_with(5, "VPN CONNECTED")]).state, Tri.TRUE)

    def test_opposite_state_is_false(self):
        self.assertEqual(self.observe([lines_with(2, "DISCONNECTED")]).reason, "opposite_state")

    def test_reliable_absence_is_false(self):
        reads = [lines_with(6, "Servers", "Settings", "Profile")] * 3
        observation = self.observe(reads)
        self.assertEqual((observation.state, observation.reason), (Tri.FALSE, "reliable_absence"))
        self.assertEqual(self._last_grabs, 2, "absence needs two newly captured frames")

    def test_only_one_healthy_capture_cannot_prove_absence(self):
        reads = [lines_with(6, "Servers", "Settings", "Profile")] * 3 + [None] * 3
        self.assertEqual(self.observe(reads).state, Tri.UNKNOWN)
        self.assertEqual(self._last_grabs, 2)

    def test_conflicting_ocr_passes_never_click_the_wrong_branch(self):
        reads = [lines_with(6, "CONNECTED"), lines_with(6, "DISCONNECTED"), None]
        self.assertEqual(self.observe(reads).reason, "conflicting_evidence")

    def test_unreadable_screen_is_unknown_not_false(self):
        for reads in ([None, None, None], [lines_with(0), lines_with(1, "x"), lines_with(2, "a")],
                      [lines_with(6, "Servers"), None, None]):
            with self.subTest(reads=reads):
                self.assertEqual(self.observe(reads).state, Tri.UNKNOWN)

    def test_near_miss_and_conflict_are_unknown(self):
        self.assertEqual(self.observe([lines_with(6, "CONNECTEO")] * 3).reason, "near_miss")
        self.assertEqual(self.observe([lines_with(6, "CONNECTED", "DISCONNECTED")]).reason, "conflicting_evidence")

    def test_strict_mode_never_infers_absence(self):
        with patch.dict(os.environ, {"JARVIS_OCR_ABSENCE": "strict"}):
            self.assertEqual(self.observe([lines_with(6, "Servers")] * 3).state, Tri.UNKNOWN)

    def test_hidden_or_background_window_is_unknown(self):
        self.assertEqual(self.observe([], foreground=999).reason, "window_not_foreground")
        self.assertEqual(self.observe([], iconic=True).reason, "window_minimized")


class ConditionHarness(unittest.TestCase):
    """Scenario execution with a scripted `ui.element_state` probe."""

    GAME = ["если текст CONNECTED в окне Happ есть:", "нажми Отключить", "иначе:", "нажми Подключить", "конец"]

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.calls, self.script = [], {}
        registry = ToolRegistry()
        register_builtin(registry, home=Path(tmp.name), working_directory=Path(tmp.name),
                         app_launcher=lambda app: True)
        registry._tools["ui.element_state"] = ToolSpec(
            "ui.element_state", "probe", (Param("element", str), Param("window", str, False, ""),
                                          Param("control_type", str, False, "")), Risk.SAFE,
            lambda element, window="", control_type="": self.probe(element))
        registry._tools["ui.click"] = ToolSpec(
            "ui.click", "click", (Param("element", str), Param("window", str, False, ""),
                                  Param("control_type", str, False, "")), Risk.SAFE,
            lambda element, window="", control_type="": self.calls.append(("click", element)) or ToolResult.success("ok"))
        self.core = JarvisCore(registry, lambda _: Channel.UI)
        store = WorkflowStore(Path(tmp.name) / "a.db")
        self.addCleanup(store.close)
        self.service = WorkflowService(store, lambda: Tier.MAX, self.core)
        self.core.workflows = self.service
        patcher = patch.object(service_module, "CONDITION_RETRY_SECONDS", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def probe(self, element):
        self.calls.append(("probe", element))
        state = self.script.get(element, Tri.UNKNOWN)
        if state is Tri.UNKNOWN:
            return ToolResult.failure("ui_unconfirmed", "Не удалось достоверно прочитать текст", state="unknown")
        return ToolResult.success("s", exists=state is Tri.TRUE, state=state.value)

    counter = 0

    def run_lines(self, lines, kind="scenario"):
        ConditionHarness.counter += 1
        ident = self.service.save("", f"T{ConditionHarness.counter}", lines, kind=kind)
        return self.service.run(ident)

    def clicks(self):
        return [c[1] for c in self.calls if c[0] == "click"]

    def test_true_runs_if_branch_only(self):
        self.script["CONNECTED"] = Tri.TRUE
        self.assertTrue(self.run_lines(self.GAME).ok)
        self.assertEqual(self.clicks(), ["Отключить"])

    def test_false_runs_else_branch_only(self):
        self.script["CONNECTED"] = Tri.FALSE          # e.g. DISCONNECTED was read
        self.assertTrue(self.run_lines(self.GAME).ok)
        self.assertEqual(self.clicks(), ["Подключить"])

    def test_unknown_never_runs_else_and_is_bounded(self):
        reply = self.run_lines(self.GAME)             # script empty -> UNKNOWN
        self.assertFalse(reply.ok)
        self.assertEqual(reply.error_code, "ui_unconfirmed")
        self.assertEqual(self.clicks(), [])
        self.assertEqual(sum(1 for c in self.calls if c[0] == "probe"), service_module.CONDITION_ATTEMPTS)
        self.assertIn("не означает", reply.message)

    def test_unknown_then_known_recovers_on_retry(self):
        answers = iter([Tri.UNKNOWN, Tri.TRUE])
        self.probe = lambda element: (self.calls.append(("probe", element)) or (
            lambda s: ToolResult.failure("ui_unconfirmed", "x", state="unknown") if s is Tri.UNKNOWN
            else ToolResult.success("s", exists=s is Tri.TRUE, state=s.value))(next(answers)))
        self.assertTrue(self.run_lines(self.GAME).ok)
        self.assertEqual(self.clicks(), ["Отключить"])

    def test_absent_form_and_nested_and_sequential_conditions(self):
        lines = ["если текст CONNECTED в окне Happ нет:", "нажми Подключить", "конец"]
        self.script["CONNECTED"] = Tri.FALSE
        self.assertTrue(self.run_lines(lines).ok)
        self.assertEqual(self.clicks(), ["Подключить"])
        self.calls.clear()
        self.script["CONNECTED"] = Tri.UNKNOWN                    # unknown is not "absent"
        self.assertFalse(self.run_lines(lines).ok)
        self.assertEqual(self.clicks(), [])
        self.calls.clear()
        self.script.update({"A": Tri.TRUE, "B": Tri.FALSE})
        nested = ["если текст A в окне W есть:", "если текст B в окне W есть:", "нажми Один", "иначе:",
                  "нажми Два", "конец", "иначе:", "нажми Три", "конец", "если текст B в окне W есть:",
                  "нажми Четыре", "иначе:", "нажми Пять", "конец"]
        self.assertTrue(self.run_lines(nested).ok)
        self.assertEqual(self.clicks(), ["Два", "Пять"])

    def test_nested_unknown_stops_before_inner_else(self):
        self.script["A"] = Tri.TRUE
        nested = ["если текст A в окне W есть:", "если текст B в окне W есть:", "нажми Один", "иначе:",
                  "нажми Два", "конец", "конец"]
        reply = self.run_lines(nested)
        self.assertFalse(reply.ok)
        self.assertEqual(self.clicks(), [])

    def test_cancellation_stops_retries(self):
        self.service._cancel.set()
        self.service.core.request_cancel()
        reply = self.run_lines(self.GAME)
        self.assertFalse(reply.ok)
        self.assertEqual(self.clicks(), [])

    def test_start_from_line_inside_branch_requires_known_condition(self):
        ident = self.service.save("", "T", self.GAME, kind="scenario")
        self.script["CONNECTED"] = Tri.UNKNOWN
        reply = self.service.run(ident, start_line=2)
        self.assertFalse(reply.ok)
        self.assertEqual(self.clicks(), [])
        self.script["CONNECTED"] = Tri.FALSE
        reply = self.service.run(ident, start_line=2)
        self.assertEqual(reply.error_code, "branch_unavailable")

    def test_bool_is_not_a_line_number(self):
        ident = self.service.save("", "T", self.GAME, kind="scenario")
        for bad in (False, True, 0, -1, "1", 1.0):
            with self.subTest(bad=bad):
                self.assertEqual(self.service.run(ident, start_line=bad).error_code, "invalid_args")

    def test_subscription_limits_are_unchanged(self):
        from jarvisai.workflows import limits
        self.assertEqual((limits.PRO_MAX_LINES, limits.PRO_SCENARIO_MAX_LINES, limits.PRO_MAX_CHARS), (70, 70, 200))
        self.assertEqual((limits.MAX_MAX_LINES, limits.MAX_SCENARIO_MAX_LINES, limits.MAX_MAX_CHARS), (70, 70, 250))


if __name__ == "__main__":
    unittest.main()
