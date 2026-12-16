"""Stage 6.4H (part 1): >2 GiB progress values, Jarvis Pro install path, model-specific thinking indicator.

Qt is NOT available in the Linux test environment: signal declarations are verified statically (AST) and all
logic lives in Qt-free helpers.  Real PySide6 delivery must still be verified on Windows."""
from __future__ import annotations

import ast
import hashlib
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from jarvisai.chat.local_models import LocalModelError, LocalModelManager, MODEL_CATALOG, ModelSpec
from jarvisai.chat.progress import INT32_MAX, coerce_count, progress_percent
from jarvisai.chat.thinking import DOT_CYCLE, INTERVAL_MS, ThinkingDots, thinking_text
from jarvisai.context_testing.service import ContextTestingService
from jarvisai.licensing.tiers import Tier

SRC = Path(__file__).resolve().parents[1] / "src" / "jarvisai"
CHAT_PAGE = SRC / "ui" / "pages" / "chat_page.py"
GIB = 1024 ** 3
BIG_VALUES = (2_147_483_648, 2_497_280_640, 4 * GIB + 12345, 10 * GIB)


def _signal_decls() -> dict[str, str]:
    """name -> source of the `Signal(...)` call for every class-level Signal in chat_page.py."""
    out = {}
    for node in ast.walk(ast.parse(CHAT_PAGE.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) \
                and getattr(node.value.func, "id", "") == "Signal":
            out[node.targets[0].id] = ast.unparse(node.value)
    return out


class ProgressSignalTests(unittest.TestCase):
    def test_progress_signals_do_not_use_int32(self):
        decls = _signal_decls()
        for name in ("progress", "worker_progress"):
            with self.subTest(signal=name):
                self.assertIn(name, decls)
                self.assertNotIn("int", decls[name].replace("object", ""), decls[name])
        self.assertEqual(decls["progress"], "Signal(str, object, object)")
        self.assertEqual(decls["worker_progress"], "Signal(object, str, object, object)")

    def test_relay_and_slot_signatures_carry_objects(self):
        src = CHAT_PAGE.read_text(encoding="utf-8")
        for name in ("_relay_progress", "_worker_progress"):
            i = src.index(f"def {name}(")
            sig = src[i:src.index(":\n", i)]
            self.assertNotIn("done: int", sig)
            self.assertNotIn("total: int", sig)

    def test_percent_exact_above_int32(self):
        self.assertGreater(2_497_280_640, INT32_MAX)
        for total in BIG_VALUES:
            with self.subTest(total=total):
                self.assertEqual(progress_percent(0, total), 0)
                self.assertEqual(progress_percent(total // 2, total), (total // 2) * 100 // total)
                self.assertEqual(progress_percent(total, total), 100)
        self.assertEqual(progress_percent(2_147_483_648, 2_497_280_640), 85)
        self.assertEqual(progress_percent(2 * GIB, 4 * GIB), 50)

    def test_values_are_never_truncated_or_wrapped(self):
        for value in BIG_VALUES:
            self.assertEqual(coerce_count(value), value)

    def test_unknown_or_bad_progress_is_indeterminate(self):
        for total in (0, -1, None, "5", True):
            self.assertIsNone(progress_percent(100, total))
        self.assertEqual(progress_percent(None, 100), 0)
        self.assertEqual(progress_percent(500, 100), 100)       # display clamp only

    def test_worker_emit_failure_cannot_abort_install(self):
        """The old code let OverflowError escape from emit() and abort the Jarvis Pro download."""
        src = CHAT_PAGE.read_text(encoding="utf-8")
        i = src.index("def _progress(self, stage")
        self.assertIn("except (OverflowError", src[i:i + 500])


def _spec(size=16, sha="", plan=Tier.MAX, mid="jarvis-pro"):
    return ModelSpec(mid, "Jarvis Pro", "t", "r/r", "model.gguf", "https://example.invalid/m.gguf",
                     size, "x", sha, plan)


class _Resp(BytesIO):
    def __init__(self, data, length=None):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Int32Emitter:
    """Behaves like Signal(int): raises OverflowError above 2**31-1 (what PySide6 did)."""
    def __init__(self):
        self.seen = []

    def __call__(self, stage, done, total):
        if done > INT32_MAX or total > INT32_MAX:
            raise OverflowError(f"Value {max(done, total)} exceeds limits of type [signed] \"int\" (4bytes).")
        self.seen.append((stage, done, total))


class _Mgr(LocalModelManager):
    def ensure_runtime(self, progress=None):
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        return self.runtime_root / "llama-server.exe"


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def _mgr(self, spec, data, tier=Tier.MAX, **kw):
        mgr = _Mgr(self.root, tier=tier, platform_name="win32", sleep=lambda s: None,
                   opener=lambda req, timeout=0: _Resp(data, **kw))
        return mgr

    def test_catalog_ids_titles_and_tiers(self):
        by_id = {s.model_id: s for s in MODEL_CATALOG}
        self.assertEqual((by_id["jarvis-nano"].title, by_id["jarvis-nano"].min_plan), ("Jarvis Nano", Tier.FREE))
        self.assertEqual((by_id["jarvis-lite"].title, by_id["jarvis-lite"].min_plan), ("Jarvis Lite", Tier.FREE))
        self.assertEqual((by_id["jarvis-pro"].title, by_id["jarvis-pro"].min_plan), ("Jarvis Medium", Tier.FREE))
        self.assertNotEqual(by_id["jarvis-pro"].model_id, by_id["jarvis-lite"].model_id)

    def test_jarvis_pro_is_larger_than_int32(self):
        """Evidence for the root cause: only the Pro file crosses 2**31 bytes."""
        sizes = {s.model_id: s.minimum_bytes for s in MODEL_CATALOG}
        self.assertGreater(sizes["jarvis-pro"], 2_000_000_000)
        self.assertLess(sizes["jarvis-lite"], INT32_MAX)

    def test_overflowing_progress_callback_does_not_abort_download(self):
        spec = _spec()
        data = b"GGUF" + b"x" * 60
        mgr = self._mgr(spec, data)
        emitter = Int32Emitter()

        def huge(stage, done, total):                 # a UI callback that blows up on every call
            raise OverflowError("2497280640")
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            path = mgr.install_model("jarvis-pro", huge)
            self.assertEqual(path.read_bytes(), data)
            self.assertTrue(mgr.catalog()[0]["installed"])
        del emitter

    def test_partial_download_is_not_installed(self):
        spec = _spec(size=16)
        data = b"GGUF" + b"x" * 60
        mgr = self._mgr(spec, data, length=len(data) + 100)       # server promised more than it sent
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            with self.assertRaises(LocalModelError):
                mgr.install_model("jarvis-pro")
            self.assertFalse(mgr.model_path("jarvis-pro").exists())
            self.assertFalse(mgr.catalog()[0]["installed"])
            self.assertEqual(mgr._partial_path(spec).read_bytes(), data)
            self.assertEqual(mgr.catalog()[0]["state"], "resume")

    def test_resume_after_restart_and_range_ignored(self):
        data = b"GGUF" + bytes(range(60))
        spec = _spec(size=len(data), sha=hashlib.sha256(data).hexdigest())
        for supports_range in (True, False):
            with self.subTest(supports_range=supports_range), patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
                interrupted = self._mgr(spec, data[:24], length=len(data))
                with self.assertRaises(LocalModelError):
                    interrupted.install_model(spec.model_id)
                restarted = self._mgr(spec, data)
                def resume(req, timeout):
                    self.assertEqual(req.get_header("Range"), "bytes=24-")
                    response = _Resp(data[24:] if supports_range else data)
                    if supports_range:
                        response.status = 206
                        response.headers["Content-Range"] = f"bytes 24-63/{len(data)}"
                    return response
                restarted._opener = resume
                target = restarted.install_model(spec.model_id)
                self.assertEqual(target.read_bytes(), data)
                self.assertFalse(restarted._partial_path(spec).exists())
                restarted.delete_model(spec.model_id)

    def test_rejects_range_from_wrong_offset(self):
        data = b"GGUF" + bytes(range(60))
        spec = _spec(size=len(data), sha=hashlib.sha256(data).hexdigest())
        mgr = self._mgr(spec, data)
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            part = mgr._partial_path(spec)
            part.parent.mkdir(parents=True)
            part.write_bytes(data[:24])
            response = _Resp(data[8:])
            response.status = 206
            response.headers["Content-Range"] = "bytes 8-63/64"
            mgr._opener = lambda req, timeout: response
            with self.assertRaisesRegex(LocalModelError, "диапазон"):
                mgr.install_model(spec.model_id)
            self.assertFalse(mgr.model_path(spec.model_id).exists())
            self.assertFalse(part.exists())

    def test_verified_complete_partial_publishes_offline(self):
        data = b"GGUF" + bytes(range(60))
        spec = _spec(size=len(data), sha=hashlib.sha256(data).hexdigest())
        mgr = self._mgr(spec, data)
        def offline(req, timeout):
            self.fail("A complete verified partial must not trigger a model download")
        mgr._opener = offline
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            part = mgr._partial_path(spec)
            part.parent.mkdir(parents=True)
            part.write_bytes(data)
            self.assertEqual(mgr.install_model(spec.model_id).read_bytes(), data)

    def test_failed_update_keeps_previous_version_available_offline(self):
        old = b"GGUF" + b"x" * 60
        new = b"GGUF" + b"y" * 60
        spec = _spec(sha=hashlib.sha256(new).hexdigest())
        mgr = self._mgr(spec, b"GGUF" + b"z" * 60)
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)), patch.dict(
                "jarvisai.chat.local_models._PREVIOUS_DIGEST", {spec.model_id: hashlib.sha256(old).hexdigest()}):
            target = mgr.model_path(spec.model_id)
            target.parent.mkdir(parents=True)
            target.write_bytes(old)
            self.assertEqual(mgr.catalog()[0]["state"], "update")
            with self.assertRaises(LocalModelError):
                mgr.install_model(spec.model_id)
            self.assertEqual(target.read_bytes(), old)
            self.assertTrue(mgr.catalog()[0]["installed"])

    def test_available_update_downloads_and_replaces_previous_weights(self):
        old = b"GGUF" + b"old" * 10
        new = b"GGUF" + b"new" * 10
        spec = _spec(sha=hashlib.sha256(new).hexdigest())
        mgr = self._mgr(spec, new)
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)), patch.dict(
                "jarvisai.chat.local_models._PREVIOUS_DIGEST", {spec.model_id: hashlib.sha256(old).hexdigest()}):
            target = mgr.model_path(spec.model_id)
            target.parent.mkdir(parents=True)
            target.write_bytes(old)
            self.assertEqual(mgr.catalog()[0]["state"], "update")
            self.assertEqual(mgr.install_model(spec.model_id).read_bytes(), new)
            self.assertEqual(mgr.catalog()[0]["state"], "installed")

    def test_detect_and_repair_same_size_damage(self):
        good = b"GGUF" + b"g" * 60
        spec = _spec(sha=hashlib.sha256(good).hexdigest())
        mgr = self._mgr(spec, good)
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            target = mgr.install_model(spec.model_id)
            target.write_bytes(b"GGUF" + b"b" * 60)
            self.assertEqual(mgr.catalog()[0]["state"], "damaged")
            mgr.install_model(spec.model_id)
            self.assertEqual(target.read_bytes(), good)

    def test_checksum_mismatch_reported_and_file_removed(self):
        data = b"GGUF" + b"y" * 60
        spec = _spec(sha=hashlib.sha256(b"other").hexdigest())
        mgr = self._mgr(spec, data)
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            with self.assertRaises(LocalModelError) as ctx:
                mgr.install_model("jarvis-pro")
        self.assertIn("Контрольная сумма", str(ctx.exception))
        self.assertFalse(mgr.model_path("jarvis-pro").exists())

    def test_failed_reinstall_keeps_existing_working_model(self):
        data = b"GGUF" + b"z" * 60
        spec = _spec(sha=hashlib.sha256(data).hexdigest())
        mgr = self._mgr(spec, data)
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            target = mgr.install_model("jarvis-pro")
            before = target.read_bytes()
            bad = self._mgr(spec, b"GGUF" + b"q" * 60)
            self.assertEqual(bad.install_model("jarvis-pro"), target)    # already valid: no download, no deletion
            self.assertEqual(target.read_bytes(), before)

    def test_retry_after_failure_succeeds(self):
        data = b"GGUF" + b"r" * 60
        spec = _spec(sha=hashlib.sha256(data).hexdigest())
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            broken = self._mgr(spec, b"GGUF" + b"b" * 60)
            with self.assertRaises(LocalModelError):
                broken.install_model("jarvis-pro")
            self.assertFalse(broken.catalog()[0]["installed"])
            good = self._mgr(spec, data)
            good.install_model("jarvis-pro")
            self.assertTrue(good.catalog()[0]["installed"])

    def test_quantized_variant_installs_and_deletes_independently(self):
        from dataclasses import replace
        original = b"GGUF" + b"a" * 12
        alternative = b"GGUF" + b"b" * 12
        spec = replace(_spec(sha=hashlib.sha256(original).hexdigest(), plan=Tier.FREE, mid="jarvis-nano"),
                       quantization="Q8_0")
        mgr = self._mgr(spec, original, tier=Tier.FREE)
        variants = {spec.model_id: {"Q4_K_M": (len(alternative), hashlib.sha256(alternative).hexdigest())}}
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)), patch(
                "jarvisai.chat.local_models._QUANTIZED_WEIGHTS", variants):
            default = mgr.install_model(spec.model_id)
            mgr.set_quantization("Q4_K_M")
            self.assertEqual(mgr.catalog()[0]["state"], "missing")
            self.assertEqual(mgr.catalog()[0]["quantization"], "Q4_K_M")

            def download(request, timeout):
                self.assertTrue(request.full_url.endswith("/r/r/resolve/main/r-Q4_K_M.gguf"))
                return _Resp(alternative)

            mgr._opener = download
            variant = mgr.install_model(spec.model_id)
            self.assertEqual(variant.read_bytes(), alternative)
            self.assertNotEqual(default, variant)
            mgr.delete_model(spec.model_id)
            self.assertFalse(variant.exists())
            mgr.set_quantization("Q8_0")
            self.assertEqual(mgr.model_path(spec.model_id).read_bytes(), original)

    def test_every_tier_model_has_each_quantization(self):
        mgr = self._mgr(_spec(), b"GGUF")
        for quantization in ("Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0"):
            mgr.set_quantization(quantization)
            for spec in MODEL_CATALOG:
                with self.subTest(id=spec.model_id, quantization=quantization):
                    selected = mgr._spec(spec.model_id)
                    self.assertEqual(selected.quantization, quantization)
                    self.assertEqual(selected.min_plan, spec.min_plan)
                    self.assertRegex(selected.sha256, "^[a-f0-9]{64}$")

    def test_pro_not_installable_without_max_tier(self):
        mgr = self._mgr(_spec(), b"GGUF", tier=Tier.PRO)
        with self.assertRaises(LocalModelError):
            mgr.install_model("jarvis-pro")


class ContextZeroTests(unittest.TestCase):
    def _service(self, override):
        from types import SimpleNamespace
        settings = SimpleNamespace(developer=SimpleNamespace(llm_context_override=override, last_working_context=0))
        svc = ContextTestingService.__new__(ContextTestingService)
        svc._s = settings
        svc._enabled = lambda: True
        svc._notice = None
        svc.limits = lambda model_id: (SimpleNamespace(effective_max=0, fits_minimum=False, gpu_layers=0),
                                       None, "model_not_installed", None)
        return svc

    def test_missing_facts_means_default_context_not_forced_value(self):
        svc = self._service(40960)
        with self.assertLogs("jarvisai.context_testing.service", "WARNING") as logs:
            self.assertIsNone(svc.launch_options_for("jarvis-lite"))
        self.assertIn("model facts unavailable", logs.output[0])
        self.assertTrue(svc._notice.startswith("selection_not_valid:40960:0"))

    def test_invalid_preference_never_accepted(self):
        svc = self._service(3999)
        svc.limits = lambda m: (__import__("types").SimpleNamespace(effective_max=8192, fits_minimum=True, gpu_layers=0),
                                object(), None, None)
        with self.assertLogs("jarvisai.context_testing.service", "WARNING"):
            self.assertIsNone(svc.launch_options_for("jarvis-lite"))


class ThinkingTests(unittest.TestCase):
    def test_model_specific_names(self):
        for name in ("Jarvis Nano", "Jarvis Lite", "Jarvis Pro", "Custom Model"):
            self.assertEqual(thinking_text(name, "думает", "is thinking", "ru", "."), f"{name} думает.")

    def test_fallback_when_identity_unknown(self):
        for name in (None, "", "   "):
            self.assertEqual(thinking_text(name, "думает", "is thinking", "ru", "."), "Jarvis думает.")
        self.assertNotIn("jarvis-pro", thinking_text("Jarvis Pro", "думает", "x", "ru", "."))

    def test_english(self):
        self.assertEqual(thinking_text("Jarvis Lite", "думает", "is thinking", "en", ".."), "Jarvis Lite is thinking..")

    def test_cycle_and_interval(self):
        self.assertEqual(INTERVAL_MS, 500)
        d = ThinkingDots("Jarvis Pro")
        d.start("Jarvis Pro")
        seen = [d.dots] + [d.tick() for _ in range(6)]
        self.assertEqual(seen, [".", "..", "...", ".", "..", "...", "."])
        self.assertEqual(DOT_CYCLE, (".", "..", "..."))

    def test_stop_resets_and_tick_is_noop_when_inactive(self):
        d = ThinkingDots()
        d.start("A")
        d.tick()
        d.stop()
        self.assertFalse(d.active)
        self.assertEqual(d.tick(), ".")
        d.start("B")
        self.assertEqual((d.name, d.dots), ("B", "."))

    def test_request_keeps_its_own_model_name(self):
        d = ThinkingDots()
        d.start("Jarvis Pro")
        selected_now = "Jarvis Nano"              # user changes the selection mid-request
        self.assertNotEqual(d.name, selected_now)
        self.assertEqual(d.name, "Jarvis Pro")

    def test_chat_page_wiring_static(self):
        src = CHAT_PAGE.read_text(encoding="utf-8")
        self.assertEqual(src.count("self._thinking_timer = QTimer(self)"), 1)    # one creation site only
        i = src.index("def _begin_thinking")
        body = src[i:src.index("def _tick_thinking")]
        self.assertIn("if self._thinking_timer is None", body)          # single lazily created timer
        self.assertIn("setInterval(INTERVAL_MS)", body)
        # Chat completion now records dictation diagnostics before ending the
        # thinking animation. Check its branch, not adjacent source lines.
        result_branch = src[src.index('if kind == "chat":', src.index('def _worker_result')):]
        self.assertIn("self._end_thinking()", result_branch.split('if kind == "gen":')[0])
        for needle in ("self._closed = True\n        self._end_thinking()",
                       "def _clear_transcript_widgets(self) -> None:\n        self._end_thinking()"):
            self.assertIn(needle, src)
        self.assertIn('row.get("title")', src)                           # name of the model that generates

    def test_i18n_keys(self):
        from jarvisai.i18n.code_flow_strings import FLOW_EN as EN, FLOW_RU as RU
        self.assertEqual(RU["llm_chat.thinking_word"], "думает")
        self.assertIn("thinking", EN["llm_chat.thinking_word"])


if __name__ == "__main__":
    unittest.main()
