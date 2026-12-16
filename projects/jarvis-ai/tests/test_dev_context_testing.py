"""Temporary developer-only LLM context testing: deterministic tests. Hardware, llama-server and weights are mocked.

Nothing here proves real 256K inference or real Windows hardware behaviour; those need a real PC and model.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from jarvisai import build_flags
from jarvisai.chat.generation import CONTEXT_TOKENS, limits_for
from jarvisai.chat.local_models import (LaunchOptions, LocalModelBusyError, LocalModelError, LocalModelManager)
from jarvisai.chat.startup_failure import StartupFailureKind, classify_startup_failure
from jarvisai.context_testing import gate
from jarvisai.context_testing.gguf_meta import GgufError, facts_from_header, read_gguf_metadata, read_model_facts
from jarvisai.context_testing.hardware import CpuInfo, GpuInfo, HardwareDetector, HardwareInfo
from jarvisai.context_testing.memory import cache_requirement, estimate_memory, max_context_fitting, padded
from jarvisai.context_testing.planner import (MAX_CONTEXT, MIN_CONTEXT, PRESETS, RuntimeCapabilities, compute_limits,
                                              detect_runtime_capabilities)
from jarvisai.context_testing.presenter import apply_message, build_card
from jarvisai.context_testing.service import ApplyStatus, ContextTestingService
from jarvisai.i18n.dev_context_strings import DEV_EN, DEV_RU
from jarvisai.licensing.tiers import LIMITS, Tier
from jarvisai.settings.schema import SCHEMA_VERSION, AppSettings, SettingsStore
from tests.dev_context_helpers import GIB, qwen3_like, write_gguf

CPU_CAPS = RuntimeCapabilities("llama-b0-bin-win-cpu-x64.zip", ("cpu",), False)
GPU_CAPS = RuntimeCapabilities("llama-b0-bin-win-cuda-x64.zip", ("cuda",), True)


def facts(tmp: Path, size: int = 2 * GIB, **over):
    return read_model_facts(write_gguf(tmp / f"m{len(list(tmp.iterdir()))}.gguf", qwen3_like(**over), size=size))


def hw(total=32 * GIB, avail=24 * GIB, gpus=()):
    return HardwareInfo(total, avail, tuple(gpus), CpuInfo("Test CPU", 6, 12, ("avx2",), True), (), (), "win32")


class _Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


class _Channel:
    """Context manager forcing the build channel for a test."""
    def __init__(self, channel):
        self.p = mock.patch.object(build_flags, "BUILD_CHANNEL", channel)

    def __enter__(self):
        self.p.start()

    def __exit__(self, *a):
        self.p.stop()


# --------------------------------------------------------------------------- hardware detection
class _FakeNvml:
    def __init__(self, devices):
        self.devices, self.shut = devices, False

    def nvmlInit(self): pass
    def nvmlShutdown(self): self.shut = True
    def nvmlDeviceGetCount(self): return len(self.devices)
    def nvmlDeviceGetHandleByIndex(self, i): return i
    def nvmlDeviceGetName(self, h): return self.devices[h][0].encode()
    def nvmlDeviceGetMemoryInfo(self, h): return types.SimpleNamespace(total=self.devices[h][1], free=self.devices[h][2])


class HardwareDetectionTests(unittest.TestCase):
    def _det(self, **kw):
        base = dict(platform_name="win32", psutil_module=types.SimpleNamespace(
            virtual_memory=lambda: types.SimpleNamespace(total=16 * GIB, available=9 * GIB),
            cpu_count=lambda logical=True: 12 if logical else 6),
            nvml_factory=lambda: (_ for _ in ()).throw(ImportError()),
            run_command=lambda cmd, timeout=10: (_ for _ in ()).throw(OSError("missing")),
            registry_reader=lambda: [], pdh_reader=lambda: None, file_exists=lambda p: False,
            cpu_name_reader=lambda: "Test CPU", cpu_features_reader=lambda: (("avx2",), True))
        base.update(kw)
        return HardwareDetector(**base)

    def test_nvidia_via_nvml_reports_total_and_free(self):
        nvml = _FakeNvml([("NVIDIA GeForce RTX Test", 8 * GIB, 6 * GIB)])
        info = self._det(nvml_factory=lambda: nvml).detect()
        self.assertEqual(info.primary_gpu.name, "NVIDIA GeForce RTX Test")
        self.assertEqual((info.primary_gpu.vram_total, info.primary_gpu.vram_free), (8 * GIB, 6 * GIB))
        self.assertTrue(nvml.shut)
        self.assertEqual((info.ram_total, info.ram_available), (16 * GIB, 9 * GIB))
        self.assertEqual(info.cpu.physical_cores, 6)

    def test_nvidia_smi_fallback(self):
        run = lambda cmd, timeout=10: "NVIDIA Test GPU, 4096, 3000\n"
        info = self._det(run_command=run).detect()
        self.assertEqual(info.primary_gpu.vram_total, 4096 * 1024 ** 2)
        self.assertEqual(info.primary_gpu.source, "nvidia-smi")

    def test_amd_registry_with_free_vram_from_pdh(self):
        reg = lambda: [{"name": "AMD Radeon Test", "vram_total": 8 * GIB}, {"name": "Microsoft Basic Render Driver", "vram_total": None}]
        info = self._det(registry_reader=reg, pdh_reader=lambda: 2 * GIB).detect()
        self.assertEqual(len(info.gpus), 1)
        self.assertEqual((info.gpus[0].vendor, info.gpus[0].vram_free), ("amd", 6 * GIB))

    def test_intel_igpu_without_vram_is_reported_unavailable(self):
        info = self._det(registry_reader=lambda: [{"name": "Intel(R) UHD Graphics", "vram_total": None}]).detect()
        g = info.gpus[0]
        self.assertEqual(g.vendor, "intel")
        self.assertIsNone(g.vram_total)
        self.assertIsNone(g.vram_free)

    def test_missing_gpu_telemetry_is_not_invented(self):
        info = self._det().detect()
        self.assertEqual(info.gpus, ())
        self.assertIsNone(info.primary_gpu)
        self.assertIn("no_gpu_detected_or_telemetry_unavailable", info.problems)

    def test_cim_names_only_when_registry_empty(self):
        run = lambda cmd, timeout=10: ("Intel(R) Arc(TM) A380\n" if cmd[0] == "powershell" else (_ for _ in ()).throw(OSError()))
        info = self._det(run_command=run).detect()
        self.assertEqual(info.gpus[0].name, "Intel(R) Arc(TM) A380")
        self.assertIsNone(info.gpus[0].vram_total)

    def test_ram_failure_reports_unavailable(self):
        bad = types.SimpleNamespace(virtual_memory=mock.Mock(side_effect=RuntimeError("x")),
                                    cpu_count=lambda logical=True: 4)
        info = self._det(psutil_module=bad).detect()
        self.assertIsNone(info.ram_total)
        self.assertIsNone(info.ram_available)
        self.assertTrue(any(p.startswith("ram_unavailable") for p in info.problems))

    def test_total_versus_available_are_distinct(self):
        info = self._det().detect()
        self.assertGreater(info.ram_total, info.ram_available)

    def test_backends_from_driver_files(self):
        present = lambda p: p.endswith("vulkan-1.dll")
        info = self._det(file_exists=present, system_dir="C:\\Windows\\System32").detect()
        self.assertIn("vulkan-loader", info.gpu_backends)
        self.assertNotIn("cuda-driver", info.gpu_backends)

    def test_non_windows_skips_registry(self):
        reg = mock.Mock(return_value=[{"name": "AMD X", "vram_total": GIB}])
        info = self._det(platform_name="linux", registry_reader=reg).detect()
        reg.assert_not_called()
        self.assertEqual(info.gpus, ())

    def test_cpu_probe_failures_do_not_raise(self):
        info = self._det(cpu_name_reader=mock.Mock(side_effect=OSError()),
                         cpu_features_reader=mock.Mock(side_effect=OSError())).detect()
        self.assertIsNone(info.cpu.name)
        self.assertFalse(info.cpu.features_known)


# --------------------------------------------------------------------------- GGUF metadata
class GgufTests(_Tmp):
    def test_parses_qwen3_like_metadata(self):
        f = facts(self.tmp)
        self.assertEqual((f.architecture, f.quantization, f.n_layers, f.context_length), ("qwen3", "Q4_K_M", 28, 40960))
        self.assertEqual(set(f.kv_heads), {8})
        self.assertEqual((f.key_length, f.value_length, f.n_vocab), (128, 128, 300))

    def test_quantization_names(self):
        for ft, name in ((2, "Q4_0"), (7, "Q8_0"), (1, "F16"), (18, "Q6_K"), (32, "BF16")):
            self.assertEqual(facts(self.tmp, **{"general.file_type": ft}).quantization, name)
        self.assertTrue(facts(self.tmp, **{"general.file_type": 9999}).quantization.startswith("unknown"))

    def test_per_layer_kv_array_is_kept(self):
        f = facts(self.tmp, **{"qwen3.attention.head_count_kv": [8] * 14 + [0] * 14})
        self.assertEqual(sum(f.kv_heads), 8 * 14)

    def test_missing_context_length_is_reported(self):
        meta = qwen3_like()
        del meta["qwen3.context_length"]
        f = read_model_facts(write_gguf(self.tmp / "n.gguf", meta, size=GIB))
        self.assertIsNone(f.context_length)
        self.assertIn("context_length_missing", f.problems)

    def test_rope_scaling_metadata_is_captured_not_applied(self):
        f = facts(self.tmp, **{"qwen3.rope.scaling.type": "yarn", "qwen3.rope.scaling.factor": 4.0,
                               "qwen3.rope.scaling.original_context_length": 32768})
        self.assertEqual((f.rope_scaling_type, f.rope_scaling_factor, f.rope_original_context), ("yarn", 4.0, 32768))
        self.assertEqual(f.context_length, 40960)       # never extended

    def test_invalid_files(self):
        bad = self.tmp / "bad.gguf"
        bad.write_bytes(b"NOPE" + b"\0" * 64)
        with self.assertRaises(GgufError):
            read_gguf_metadata(bad)
        with self.assertRaises(GgufError):
            read_gguf_metadata(self.tmp / "missing.gguf")
        good = write_gguf(self.tmp / "t.gguf", qwen3_like())
        good.write_bytes(good.read_bytes()[:60])
        with self.assertRaises(GgufError):
            read_gguf_metadata(good)
        v1 = write_gguf(self.tmp / "v1.gguf", qwen3_like(), version=1)
        with self.assertRaises(GgufError):
            read_gguf_metadata(v1)

    def test_no_architecture_is_rejected(self):
        with self.assertRaises(GgufError):
            facts_from_header(read_gguf_metadata(write_gguf(self.tmp / "a.gguf", {"general.name": "x"})))


# --------------------------------------------------------------------------- memory estimation
class MemoryEstimationTests(_Tmp):
    def test_gemma3_local_layers_use_bounded_cache(self):
        meta = {
            "general.architecture": "gemma3", "general.file_type": 7, "gemma3.block_count": 34,
            "gemma3.embedding_length": 2560, "gemma3.attention.head_count": 8,
            "gemma3.attention.head_count_kv": 4, "gemma3.attention.key_length": 256,
            "gemma3.attention.value_length": 256, "gemma3.context_length": 131_072,
            "gemma3.attention.sliding_window": 1024,
        }
        model = read_model_facts(write_gguf(self.tmp / "gemma.gguf", meta, size=4 * GIB))
        estimate = estimate_memory(model, 98_000, gpu_layers=34)
        self.assertEqual(sum(model.swa_layers), 29)
        self.assertEqual(estimate.kv_bytes, (29 * 1536 + 5 * padded(98_000)) * 4096)

    def test_kv_formula_uses_model_metadata(self):
        f = facts(self.tmp)
        req = cache_requirement(f)
        self.assertEqual(req.per_token_bytes, 28 * 8 * (128 + 128) * 2)     # layers * kv heads * (k+v) * f16
        self.assertFalse(req.uncertain)

    def test_kv_scales_with_model_not_a_constant(self):
        small = facts(self.tmp, **{"qwen3.block_count": 14})
        big = facts(self.tmp)
        self.assertEqual(cache_requirement(big).per_token_bytes, 2 * cache_requirement(small).per_token_bytes)

    def test_cache_precision_changes_estimate(self):
        f = facts(self.tmp)
        f16 = estimate_memory(f, 32_000, kv_type="f16").kv_bytes
        q8 = estimate_memory(f, 32_000, kv_type="q8_0").kv_bytes
        self.assertLess(q8, f16)

    def test_context_is_padded_to_256(self):
        f = facts(self.tmp)
        self.assertEqual(estimate_memory(f, 4_000).n_ctx, 4096)

    def test_quantizations_change_weights_not_kv(self):
        q4 = facts(self.tmp, size=2 * GIB)
        q8 = facts(self.tmp, size=4 * GIB, **{"general.file_type": 7})
        a, b = estimate_memory(q4, 8_000), estimate_memory(q8, 8_000)
        self.assertEqual(a.kv_bytes, b.kv_bytes)
        self.assertGreater(b.weights_bytes, a.weights_bytes)
        self.assertGreater(b.ram_bytes, a.ram_bytes)

    def test_estimate_grows_with_context(self):
        f = facts(self.tmp)
        self.assertLess(estimate_memory(f, 8_000).ram_bytes, estimate_memory(f, 64_000).ram_bytes)

    def test_hybrid_layers_without_kv_cost_nothing(self):
        dense = cache_requirement(facts(self.tmp)).per_token_bytes
        hybrid = facts(self.tmp, **{"qwen3.attention.head_count_kv": [8] * 14 + [0] * 14})
        self.assertEqual(cache_requirement(hybrid).per_token_bytes, dense / 2)

    def test_recurrent_architecture_has_constant_state_and_is_uncertain(self):
        meta = {"general.architecture": "mamba", "general.file_type": 2, "mamba.block_count": 24,
                "mamba.embedding_length": 1024, "mamba.context_length": 1048576, "mamba.ssm.conv_kernel": 4,
                "mamba.ssm.inner_size": 2048, "mamba.ssm.state_size": 16, "mamba.attention.head_count_kv": 0,
                "mamba.attention.head_count": 0}
        f = read_model_facts(write_gguf(self.tmp / "mamba.gguf", meta, size=GIB))
        req = cache_requirement(f)
        self.assertEqual(req.per_token_bytes, 0)
        self.assertGreater(req.constant_bytes, 0)
        self.assertTrue(req.uncertain)
        self.assertEqual(estimate_memory(f, 8_000).kv_bytes, estimate_memory(f, 200_000).kv_bytes)

    def test_unknown_architecture_and_sliding_window_are_flagged_uncertain(self):
        unknown = read_model_facts(write_gguf(self.tmp / "g.gguf", {
            "general.architecture": "other", "other.block_count": 4, "other.embedding_length": 512,
            "other.attention.head_count": 4, "other.attention.head_count_kv": 1,
            "other.attention.key_length": 64, "other.attention.sliding_window": 512}, size=GIB))
        req = cache_requirement(unknown)
        self.assertTrue(req.uncertain)
        self.assertIn("sliding_window_upper_bound", req.notes)
        self.assertIn("architecture_not_in_standard_list", req.notes)

    def test_insufficient_metadata_returns_none(self):
        f = read_model_facts(write_gguf(self.tmp / "x.gguf", {"general.architecture": "qwen3"}, size=GIB))
        self.assertIsNone(estimate_memory(f, 8_000))
        self.assertIsNone(max_context_fitting(f, ram_budget=GIB, ceiling=100_000))

    def test_partial_offload_moves_memory_to_vram(self):
        f = facts(self.tmp, size=4 * GIB)
        cpu = estimate_memory(f, 32_000)
        part = estimate_memory(f, 32_000, gpu_layers=14)
        self.assertGreater(part.vram_bytes, 0)
        self.assertLess(part.ram_bytes, cpu.ram_bytes)
        self.assertEqual(cpu.vram_bytes, 0)

    def test_max_context_is_monotonic_in_budget(self):
        f = facts(self.tmp, **{"qwen3.context_length": 262144})
        sizes = [max_context_fitting(f, ram_budget=b * GIB, ceiling=256_000) for b in (3, 6, 12, 48)]
        self.assertEqual(sizes, sorted(sizes))
        self.assertEqual(sizes[-1], 256_000)


# --------------------------------------------------------------------------- effective limits
class EffectiveLimitsTests(_Tmp):
    def test_model_limit_caps_even_with_huge_ram(self):
        lim = compute_limits(facts(self.tmp), hw(128 * GIB, 100 * GIB), CPU_CAPS)
        self.assertEqual(lim.effective_max, 40960)
        self.assertEqual(lim.limiting_factor, "model")
        self.assertEqual(lim.recommended, 32_000)
        enabled = [p.tokens for p in lim.presets if p.enabled]
        self.assertEqual(enabled, [4_000, 8_000, 16_000, 32_000])
        self.assertTrue(all(p.reason == "model_limit" for p in lim.presets if not p.enabled))

    def test_model_supporting_256k_with_plenty_ram(self):
        lim = compute_limits(facts(self.tmp, **{"qwen3.context_length": 1_000_000}), hw(256 * GIB, 200 * GIB), CPU_CAPS)
        self.assertEqual(lim.effective_max, 1_000_000)
        self.assertEqual(lim.recommended, 256_000)
        self.assertTrue(all(p.enabled for p in lim.presets))

    def test_memory_limits_context_and_explains(self):
        f = facts(self.tmp, size=2 * GIB, **{"qwen3.context_length": 262144})
        lim = compute_limits(f, hw(8 * GIB, 6 * GIB), CPU_CAPS)
        self.assertEqual(lim.limiting_factor, "memory")
        self.assertLess(lim.effective_max, 256_000)
        self.assertLessEqual(lim.recommended_max, lim.effective_max)
        self.assertTrue(any(p.reason == "memory" for p in lim.presets))
        self.assertEqual(lim.effective_max % 1000, 0)

    def test_recommended_is_32k_when_pc_supports_only_that(self):
        f = facts(self.tmp, size=2 * GIB, **{"qwen3.context_length": 262144})
        # find a RAM size where the hard limit lands between 32K and 64K
        for avail_gb in [x / 10 for x in range(50, 200)]:
            lim = compute_limits(f, hw(64 * GIB, int(avail_gb * GIB) + 2 * GIB + 6 * GIB), CPU_CAPS)
            if 32_000 <= lim.recommended_max < 64_000:
                self.assertEqual(lim.recommended, 32_000)
                self.assertTrue(next(p for p in lim.presets if p.tokens == 32_000).enabled)
                return
        self.fail("no RAM size produced a 32K-only configuration")

    def test_nothing_fits(self):
        lim = compute_limits(facts(self.tmp, size=8 * GIB), hw(8 * GIB, 3 * GIB), CPU_CAPS)
        self.assertFalse(lim.fits_minimum)
        self.assertIsNone(lim.recommended)
        self.assertFalse(any(p.enabled for p in lim.presets))

    def test_available_memory_not_total_is_used(self):
        f = facts(self.tmp, **{"qwen3.context_length": 262144})
        busy = compute_limits(f, hw(32 * GIB, 6 * GIB), CPU_CAPS)
        idle = compute_limits(f, hw(32 * GIB, 28 * GIB), CPU_CAPS)
        self.assertLess(busy.effective_max, idle.effective_max)

    def test_running_server_memory_is_returned_on_reload(self):
        f = facts(self.tmp, size=2 * GIB, **{"qwen3.context_length": 262144})
        without = compute_limits(f, hw(16 * GIB, 6 * GIB), CPU_CAPS)
        with_srv = compute_limits(f, hw(16 * GIB, 6 * GIB), CPU_CAPS, server_resident_bytes=4 * GIB)
        self.assertGreater(with_srv.effective_max, without.effective_max)

    def test_unknown_ram_is_not_invented(self):
        lim = compute_limits(facts(self.tmp), HardwareInfo(None, None), CPU_CAPS)
        self.assertFalse(lim.memory_known)
        self.assertTrue(lim.uncertain)
        self.assertEqual(lim.recommended_max, CONTEXT_TOKENS)
        self.assertIn("ram_unknown_values_unverified", lim.notes)

    def test_unknown_model_context_limits_to_default(self):
        meta = qwen3_like()
        del meta["qwen3.context_length"]
        f = read_model_facts(write_gguf(self.tmp / "u.gguf", meta, size=GIB))
        lim = compute_limits(f, hw(), CPU_CAPS)
        self.assertEqual(lim.effective_max, CONTEXT_TOKENS)

    def test_uninspected_model_disables_everything(self):
        lim = compute_limits(None, hw(), CPU_CAPS)
        self.assertFalse(lim.model_inspected)
        self.assertFalse(any(p.enabled for p in lim.presets))

    def test_cpu_only_runtime_never_plans_gpu_layers(self):
        gpu = GpuInfo("GPU", "nvidia", 12 * GIB, 11 * GIB, "nvml")
        lim = compute_limits(facts(self.tmp, size=4 * GIB), hw(gpus=[gpu]), CPU_CAPS)
        self.assertEqual((lim.gpu_layers, lim.gpu_note), (0, "runtime_cpu_only"))

    def test_partial_offload_planned_when_runtime_supports_gpu(self):
        f = facts(self.tmp, size=4 * GIB, **{"qwen3.context_length": 262144})
        gpu = GpuInfo("GPU", "nvidia", 6 * GIB, 5 * GIB, "nvml")
        small_ram = hw(8 * GIB, 5 * GIB, [gpu])
        cpu = compute_limits(f, small_ram, CPU_CAPS)
        offl = compute_limits(f, small_ram, GPU_CAPS)
        self.assertGreater(offl.gpu_layers, 0)
        self.assertGreaterEqual(offl.effective_max, cpu.effective_max)

    def test_gpu_with_unknown_free_vram_is_not_used(self):
        gpu = GpuInfo("GPU", "amd", 8 * GIB, None, "registry")
        lim = compute_limits(facts(self.tmp), hw(gpus=[gpu]), GPU_CAPS)
        self.assertEqual((lim.gpu_layers, lim.gpu_note), (0, "vram_unknown"))

    def test_limited_vram_gpu_still_works_via_ram(self):
        gpu = GpuInfo("Tiny GPU", "nvidia", 2 * GIB, 1 * GIB, "nvml")
        lim = compute_limits(facts(self.tmp, size=4 * GIB), hw(32 * GIB, 24 * GIB, [gpu]), GPU_CAPS)
        self.assertTrue(lim.fits_minimum)
        self.assertEqual(lim.effective_max, 40960)

    def test_runtime_capability_detection(self):
        self.assertFalse(detect_runtime_capabilities("llama-b12116-bin-win-cpu-x64.zip").gpu_offload)
        self.assertTrue(detect_runtime_capabilities("llama-b1-bin-win-vulkan-x64.zip").gpu_offload)


class PresetTests(unittest.TestCase):
    def test_all_presets_and_range(self):
        self.assertEqual(PRESETS, (4000, 8000, 16000, 32000, 64000, 128000, 192000, 256000))
        self.assertEqual((MIN_CONTEXT, MAX_CONTEXT), (4000, 2**31 - 1))

    def test_labels(self):
        lim = compute_limits(None, hw(), CPU_CAPS)
        self.assertEqual([p.label for p in lim.presets], ["4K", "8K", "16K", "32K", "64K", "128K", "192K", "256K"])


# --------------------------------------------------------------------------- manager / service integration
class _FakeProc:
    _next_pid = 1000

    def __init__(self, exit_code=None):
        self.exit_code = exit_code
        _FakeProc._next_pid += 1
        self.pid = _FakeProc._next_pid

    def poll(self): return self.exit_code
    def terminate(self): self.exit_code = 0
    def kill(self): self.exit_code = 0
    def wait(self, timeout=None): return self.exit_code


class _Resp:
    def __init__(self, status=200, body=b"{}"):
        self.status, self._b = status, body

    def read(self, n=-1): return self._b
    def __enter__(self): return self
    def __exit__(self, *a): return False


class ServiceHarness(_Tmp):
    """A real LocalModelManager with only the OS boundaries faked (popen, HTTP, runtime, model validity)."""

    def setUp(self):
        super().setUp()
        self.model_file = write_gguf(self.tmp / "model.gguf", qwen3_like(), size=2 * GIB)
        self.commands: list[list[str]] = []
        self.fail_with: dict | None = None
        self.props_ctx: int | None = None

        def popen(cmd, **kw):
            self.commands.append(list(cmd))
            if self.fail_with:
                kw["stdout"].write(self.fail_with["log"])
                kw["stdout"].flush()
                return _FakeProc(self.fail_with["code"])
            return _FakeProc()

        def opener(req, timeout=None):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/props"):
                if self.props_ctx is None:
                    raise OSError("no props")
                return _Resp(200, json.dumps({"default_generation_settings": {"n_ctx": self.props_ctx}}).encode())
            return _Resp(200)

        self.mgr = LocalModelManager(self.tmp / "models", tier=Tier.FREE, opener=opener, popen_factory=popen,
                                     platform_name="win32", sleep=lambda s: None)
        self.addCleanup(self.mgr.shutdown)
        self.mgr.ensure_runtime = lambda progress=None: self.tmp / "llama-server.exe"
        self.mgr._model_is_valid = lambda spec: True
        self.mgr.model_path = lambda model_id: self.model_file
        self.settings = AppSettings()
        self.saves = 0
        self.hardware = hw(32 * GIB, 24 * GIB)
        det = mock.Mock()
        det.detect.return_value = self.hardware
        det.memory.return_value = (self.hardware.ram_total, self.hardware.ram_available, None)
        self.det = det
        self.busy = False
        self.svc = ContextTestingService(self.settings, self.mgr, detector=det, request_save=self._save,
                                         busy_check=lambda: self.busy, capabilities=CPU_CAPS,
                                         model_path=lambda m: self.model_file, rss_reader=lambda pid: 0)
        self.mgr.set_context_provider(self.svc.launch_options_for)
        self.model = "jarvis-nano"

    def _save(self):
        self.saves += 1

    def ctx_arg(self, cmd=None):
        cmd = cmd or self.commands[-1]
        return int(cmd[cmd.index("--ctx-size") + 1])


class RuntimePropagationTests(ServiceHarness):
    def test_default_start_is_unchanged_production_behaviour(self):
        self.mgr.set_context_provider(None)
        self.mgr.reload_with_context(self.model, LaunchOptions())
        cmd = self.commands[-1]
        self.assertEqual(self.ctx_arg(cmd), 4096)
        self.assertEqual(cmd[cmd.index("--n-gpu-layers") + 1], "0")

    def test_regular_context_is_available_with_developer_tools_disabled(self):
        self.svc._enabled = lambda: False
        self.settings.developer.llm_context_override = 98_000
        self.settings.chat.context_tokens = 64_000
        self.mgr.set_context_provider(self.svc.chat_launch_options_for)
        self.assertEqual(self.mgr.context_capacity(self.model), 16_000)  # Free uses automatic mode.
        self.mgr.set_tier(Tier.MAX)
        self.assertEqual(self.mgr.context_capacity(self.model), 40_960)  # Model metadata limits 64K.
        self.det.memory.return_value = (None, None, "unavailable")
        options = self.svc.chat_launch_options_for(self.model)
        self.assertEqual(options.n_ctx, 40_960)
        self.assertTrue(options.retry_default)
        self.assertEqual(options.retry_windows, (32_000, 16_000, 8_000))

    def test_manual_context_is_attempted_even_when_mode_memory_is_low(self):
        model = read_model_facts(write_gguf(self.tmp / "gemma.gguf", {
            "general.architecture": "gemma3", "general.file_type": 7, "gemma3.block_count": 34,
            "gemma3.embedding_length": 2560, "gemma3.attention.head_count": 8,
            "gemma3.attention.head_count_kv": 4, "gemma3.attention.key_length": 256,
            "gemma3.attention.value_length": 256, "gemma3.context_length": 131_072,
            "gemma3.attention.sliding_window": 1024,
        }, size=4 * GIB))
        gpu = GpuInfo("Test GPU", "nvidia", 8 * GIB, 8 * GIB, "nvml")
        self.det.detect.return_value = hw(16 * GIB, 5 * GIB, [gpu])
        self.det.memory.return_value = (16 * GIB, 5 * GIB, None)
        self.mgr.set_tier(Tier.MAX)
        self.settings.chat.context_tokens = 98_000
        with mock.patch.object(self.svc, "model_facts", return_value=(model, None)):
            cpu = self.svc.chat_launch_options_for(self.model, compute_mode="cpu")
            self.assertEqual(cpu.n_ctx, 98_000)
            self.assertTrue(cpu.retry_default)
            self.assertEqual(cpu.retry_windows, ())
            self.assertEqual(self.svc.chat_launch_options_for(self.model, compute_mode="gpu").n_ctx, 98_000)

    def test_context_policy_refreshes_running_model_on_next_request(self):
        self.mgr.set_tier(Tier.PRO)
        self.mgr.set_context_provider(self.svc.chat_launch_options_for)
        self.mgr._start_server_locked(self.model)
        self.settings.chat.context_tokens = 32_000
        self.mgr.invalidate_context()
        self.assertEqual(self.mgr.context_capacity(self.model), 32_000)
        with mock.patch.object(self.mgr, "_chat_request", return_value="reply") as chat:
            self.mgr.chat_ex(self.model, [{"role": "user", "content": "Hello"}])
        self.assertEqual([self.ctx_arg(command) for command in self.commands], [16_000, 32_000])
        self.assertEqual(chat.call_args.args[1], 32_000)

    def test_regular_start_retries_once_with_smaller_window_after_memory_error(self):
        original = self.mgr._popen
        def popen(command, **kwargs):
            self.fail_with = {"code": 1, "log": "failed to allocate buffer"} if self.ctx_arg(command) > 4096 else None
            return original(command, **kwargs)

        self.mgr._popen = popen
        self.mgr.set_context_provider(self.svc.chat_launch_options_for)
        self.mgr._start_server_locked(self.model)
        self.assertEqual([self.ctx_arg(command) for command in self.commands], [16_000, 4096])
        self.assertEqual(self.mgr.context_capacity(self.model), 4096)
        self.assertEqual(self.settings.chat.context_tokens, 0)

    def test_apply_passes_selected_context_to_llama_server(self):
        r = self.svc.apply(self.model, 32_000)
        self.assertEqual(r.status, ApplyStatus.APPLIED)
        self.assertEqual(self.ctx_arg(), 32_000)
        self.assertEqual(self.mgr.active_runtime_config()["n_ctx"], 32_000)
        self.assertEqual(r.active_context, 32_000)

    def test_apply_reloads_the_model_for_each_change(self):
        self.svc.apply(self.model, 8_000)
        self.svc.apply(self.model, 16_000)
        self.assertEqual([self.ctx_arg(c) for c in self.commands], [8_000, 16_000])

    def test_settings_persisted_only_after_success(self):
        self.svc.apply(self.model, 16_000)
        self.assertEqual((self.settings.developer.llm_context_override, self.settings.developer.last_working_context), (16_000, 16_000))
        self.assertEqual(self.saves, 1)

    def test_selected_context_applies_to_later_chat_sessions(self):
        self.settings.developer.llm_context_override = 16_000
        self.mgr._start_server_locked(self.model)
        self.assertEqual(self.ctx_arg(), 16_000)

    def test_generation_limits_follow_the_effective_context(self):
        small, big = limits_for(self.model, context_tokens=4096), limits_for(self.model, context_tokens=64_000)
        self.assertGreater(big.history_budget_tokens, small.history_budget_tokens)
        self.assertEqual(big.context_tokens, 64_000)

    def test_server_confirmation_with_padding(self):
        self.props_ctx = 4096                       # llama.cpp pads n_ctx to a multiple of 256
        r = self.svc.apply(self.model, 4_000)
        self.assertTrue(r.confirmed_by_server)

    def test_server_mismatch_is_reported(self):
        self.props_ctx = 8192
        r = self.svc.apply(self.model, 16_000)
        self.assertFalse(r.confirmed_by_server)
        self.assertEqual(r.server_reported_ctx, 8192)

    def test_unconfirmed_when_server_silent(self):
        self.props_ctx = None
        self.assertIsNone(self.svc.apply(self.model, 16_000).confirmed_by_server)

    def test_context_never_changed_during_active_request(self):
        self.mgr._inflight = 1
        with self.assertRaises(LocalModelBusyError):
            self.mgr.reload_with_context(self.model, LaunchOptions(8_000))
        self.assertEqual(self.svc.apply(self.model, 8_000).status, ApplyStatus.BUSY)
        self.assertEqual(self.commands, [])
        self.assertEqual(self.settings.developer.llm_context_override, 0)

    def test_chat_ui_busy_blocks_apply(self):
        self.busy = True
        self.assertEqual(self.svc.apply(self.model, 8_000).status, ApplyStatus.BUSY)
        self.assertEqual(self.commands, [])

    def test_provider_exception_falls_back_to_default(self):
        self.mgr.set_context_provider(mock.Mock(side_effect=RuntimeError("boom")))
        self.mgr._start_server_locked(self.model)
        self.assertEqual(self.ctx_arg(), 4096)

    def test_garbage_provider_values_are_rejected(self):
        for bad in (LaunchOptions(5), LaunchOptions(MAX_CONTEXT + 1), "x", LaunchOptions(8000, -1)):
            self.mgr.set_context_provider(lambda m, b=bad: b)
            self.mgr._start_server_locked(self.model)
            self.assertEqual(self.ctx_arg(), 4096)


class StartupFailureRollbackTests(ServiceHarness):
    def test_oom_failure_is_classified_and_rolls_back(self):
        self.assertEqual(self.svc.apply(self.model, 16_000).status, ApplyStatus.APPLIED)
        self.fail_with = {"code": 0xC0000017, "log": "llama_kv_cache: failed to allocate buffer for kv cache\n"}
        r = self.svc.apply(self.model, 40_000)
        self.assertEqual(r.status, ApplyStatus.STARTUP_FAILED)
        self.assertEqual(r.failure.kind, StartupFailureKind.OUT_OF_MEMORY)
        self.assertIsNone(r.active_context)                # never claims the new context was applied
        self.assertEqual(self.settings.developer.llm_context_override, 16_000)     # last working preserved
        self.assertEqual(self.settings.developer.last_working_context, 16_000)
        self.assertEqual(r.previous_working, 16_000)
        self.assertIsNone(self.mgr.active_runtime_config())
        self.assertEqual(self.saves, 1)                    # only the first, successful apply saved

    def test_next_start_after_failure_uses_last_working_config(self):
        self.svc.apply(self.model, 16_000)
        self.fail_with = {"code": 1, "log": "out of memory"}
        self.svc.apply(self.model, 40_000)
        self.fail_with = None
        self.mgr._start_server_locked(self.model)
        self.assertEqual(self.ctx_arg(), 16_000)

    def test_failure_without_prior_config_keeps_default(self):
        self.fail_with = {"code": 1, "log": "std::bad_alloc"}
        r = self.svc.apply(self.model, 8_000)
        self.assertEqual(r.status, ApplyStatus.STARTUP_FAILED)
        self.assertEqual(self.settings.developer.llm_context_override, 0)
        self.fail_with = None
        self.mgr._start_server_locked(self.model)
        self.assertEqual(self.ctx_arg(), 4096)

    def test_failure_does_not_raise_out_of_service(self):
        self.fail_with = {"code": 0xC0000005, "log": "access violation"}
        self.assertEqual(self.svc.apply(self.model, 8_000).status, ApplyStatus.STARTUP_FAILED)

    def test_user_can_retry_with_smaller_context(self):
        self.fail_with = {"code": 1, "log": "unable to allocate"}
        self.svc.apply(self.model, 40_000)
        self.fail_with = None
        self.assertEqual(self.svc.apply(self.model, 8_000).status, ApplyStatus.APPLIED)
        self.assertEqual(self.settings.developer.llm_context_override, 8_000)

    def test_setting_above_estimate_passes_to_runtime(self):
        result = self.svc.apply(self.model, 300_000)
        self.assertEqual((result.status, result.effective_max), (ApplyStatus.APPLIED, 40960))
        self.assertEqual(self.ctx_arg(), 300_000)
        self.assertEqual(self.svc.launch_options_for(self.model).n_ctx, 300_000)

    def test_failure_message_names_rollback_not_success(self):
        self.svc.apply(self.model, 16_000)
        self.fail_with = {"code": 1, "log": "out of memory"}
        text = apply_message(self.svc.apply(self.model, 40_000), lambda k: DEV_EN[k])
        self.assertIn("NOT applied", text)
        self.assertIn("16", text)


class ClassifierTests(unittest.TestCase):
    def test_kinds(self):
        c = lambda log, code=1, **kw: classify_startup_failure(log, code, requested_context=8000, **kw).kind
        self.assertEqual(c("ggml: failed to allocate CPU buffer"), StartupFailureKind.OUT_OF_MEMORY)
        self.assertEqual(c("", 0xC0000017), StartupFailureKind.OUT_OF_MEMORY)
        self.assertEqual(c("error: n_ctx is too large; failed to create context"), StartupFailureKind.CONTEXT_TOO_LARGE)
        self.assertEqual(c("error loading model: bad file"), StartupFailureKind.MODEL_LOAD_ERROR)
        self.assertEqual(c("", None, timed_out=True), StartupFailureKind.TIMEOUT)
        self.assertEqual(c("access violation", 0xC0000005), StartupFailureKind.PROCESS_CRASH)
        self.assertEqual(c("something", 2), StartupFailureKind.UNKNOWN)

    def test_detail_is_trimmed(self):
        f = classify_startup_failure("x" * 5000, 1, requested_context=4000)
        self.assertLessEqual(len(f.detail), 400)


class ModelChangeTests(ServiceHarness):
    def test_preference_kept_when_valid_for_new_model(self):
        self.settings.developer.llm_context_override = 16_000
        other = write_gguf(self.tmp / "other.gguf", qwen3_like(**{"qwen3.context_length": 32768}), size=GIB)
        self.svc._model_path = lambda m: other
        self.assertEqual(self.svc.launch_options_for("jarvis-lite").n_ctx, 16_000)

    def test_above_model_recommendation_remains_selected(self):
        self.settings.developer.llm_context_override = 64_000
        self.assertEqual(self.svc.launch_options_for(self.model).n_ctx, 64_000)
        vm = build_card(self.svc.view(self.model), lambda k: DEV_EN[k])
        self.assertEqual(vm.initial, 64_000)
        self.assertTrue(any("40 960" in warning for warning in vm.warnings))

    def test_limits_recalculated_per_model(self):
        a = self.svc.limits(self.model)[0].effective_max
        other = write_gguf(self.tmp / "o.gguf", qwen3_like(**{"qwen3.context_length": 16384}), size=GIB)
        self.svc._model_path = lambda m: other
        self.assertEqual((a, self.svc.limits(self.model)[0].effective_max), (40960, 16384))

    def test_missing_model_file(self):
        self.svc._model_path = lambda m: None
        self.assertEqual(self.svc.apply(self.model, 8_000).status, ApplyStatus.MODEL_UNAVAILABLE)
        self.assertEqual(self.svc.view(self.model).facts_error, "model_not_installed")

    def test_unreadable_model_file(self):
        bad = self.tmp / "bad.gguf"
        bad.write_bytes(b"junk" * 100)
        self.svc._model_path = lambda m: bad
        self.assertTrue(self.svc.view(self.model).facts_error.startswith("gguf_error"))

    def test_facts_cache_invalidates_when_file_changes(self):
        first = self.svc.model_facts(self.model)[0]
        original_size = self.model_file.stat().st_size
        # create_sparse_file() refuses to overwrite (CREATE_NEW) by design, so build the replacement at a
        # sibling path and swap it in atomically; the final path stays exactly self.model_file.
        replacement = self.model_file.with_name("model.updated.gguf")
        try:
            write_gguf(replacement, qwen3_like(**{"qwen3.context_length": 8192}), size=3 * GIB)
            os.replace(replacement, self.model_file)
        finally:
            try:
                replacement.unlink()
            except FileNotFoundError:
                pass
        self.assertFalse(replacement.exists())
        self.assertEqual(self.mgr.model_path(self.model), self.model_file)
        self.assertEqual(self.model_file.stat().st_size, 3 * GIB)
        self.assertNotEqual(self.model_file.stat().st_size, original_size)
        second = self.svc.model_facts(self.model)[0]
        self.assertEqual(second.context_length, 8192)
        self.assertNotEqual(first.context_length, second.context_length)


class InvalidValueTests(ServiceHarness):
    def test_invalid_values_rejected(self):
        for bad in (True, "8000", 3999, 0, -5, MAX_CONTEXT + 1, 8000.0, None):
            r = self.svc.apply(self.model, bad)
            self.assertEqual(r.status, ApplyStatus.INVALID_VALUE, bad)
        self.assertEqual(self.commands, [])
        self.assertEqual(self.settings.developer.llm_context_override, 0)

    def test_boundaries_valid_for_the_range(self):
        for ok in (4000, 4096):
            self.assertEqual(self.svc.apply(self.model, ok).status, ApplyStatus.APPLIED)


# --------------------------------------------------------------------------- developer gating
class DeveloperGateTests(ServiceHarness):
    def test_enabled_only_for_development_channel(self):
        with _Channel("development"):
            self.assertTrue(gate.developer_context_enabled())
        for channel in ("production", "", None, "Development", "dev", 1):
            with _Channel(channel):
                self.assertFalse(gate.developer_context_enabled(), channel)

    def test_environment_can_only_switch_off(self):
        with _Channel("development"), mock.patch.dict(os.environ, {"JARVISAI_DEVELOPER_TOOLS": "0"}):
            self.assertFalse(gate.developer_context_enabled())
        with _Channel("production"), mock.patch.dict(os.environ, {"JARVISAI_DEVELOPER_TOOLS": "1",
                                                                  "JARVISAI_BUILD_CHANNEL": "development"}):
            self.assertFalse(gate.developer_context_enabled())

    def test_production_service_is_inert(self):
        svc = ContextTestingService(self.settings, self.mgr, detector=self.det, capabilities=CPU_CAPS,
                                    model_path=lambda m: self.model_file)       # real gate, not injected
        with _Channel("production"):
            self.assertFalse(svc.enabled)
            self.assertEqual(svc.apply(self.model, 16_000).status, ApplyStatus.DEVELOPER_DISABLED)
            self.assertEqual(self.commands, [])
            self.settings.developer.llm_context_override = 64_000
            self.assertIsNone(svc.launch_options_for(self.model))                # stored override has no effect
            self.mgr.set_context_provider(svc.launch_options_for)
            self.mgr._start_server_locked(self.model)
            self.assertEqual(self.ctx_arg(), 4096)

    def test_production_sanitize_wipes_stored_override(self):
        s = AppSettings()
        s.developer.llm_context_override = s.developer.last_working_context = 64_000
        with _Channel("production"):
            s.sanitize()
        self.assertEqual((s.developer.llm_context_override, s.developer.last_working_context), (0, 0))

    def test_production_settings_file_cannot_activate_override(self):
        store = SettingsStore(self.tmp / "settings.json")
        (self.tmp / "settings.json").write_text(json.dumps({"developer": {"llm_context_override": 128000}}))
        with _Channel("production"):
            self.assertEqual(store.load().developer.llm_context_override, 0)
        with _Channel("development"):
            self.assertEqual(store.load().developer.llm_context_override, 128000)

    def test_settings_page_hook_is_guarded(self):
        src = (Path(__file__).resolve().parents[1] / "src/jarvisai/ui/pages/settings_page.py").read_text(encoding="utf-8")
        self.assertIn("developer_context.enabled", src)
    def test_build_channel_script(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("bc", Path(__file__).resolve().parents[1] / "scripts/build_channel.py")
        bc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bc)
        flag = self.tmp / "build_flags.py"
        flag.write_text('"""x"""\nBUILD_CHANNEL = "development"\n', encoding="utf-8")
        self.assertEqual(bc.read_channel(flag), "development")
        self.assertTrue(bc.check_release(flag))
        bc.set_channel("production", flag)
        self.assertEqual(bc.read_channel(flag), "production")
        self.assertEqual(bc.check_release(flag), [])
        with self.assertRaises(ValueError):
            bc.set_channel("beta", flag)
        flag.write_text("BUILD_CHANNEL = 'weird'\n", encoding="utf-8")
        self.assertTrue(bc.check_release(flag))


# --------------------------------------------------------------------------- persistence / migration
class PersistenceTests(_Tmp):
    def test_roundtrip(self):
        store = SettingsStore(self.tmp / "s.json")
        s = AppSettings()
        s.developer.llm_context_override = 64_000
        s.developer.last_working_context = 32_000
        with _Channel("development"):
            store.save(s)
            loaded = store.load()
        self.assertEqual((loaded.developer.llm_context_override, loaded.developer.last_working_context), (64_000, 32_000))
        self.assertEqual(loaded.version, SCHEMA_VERSION)

    def test_v1_file_migrates_without_touching_other_settings(self):
        old = {"version": 1, "general": {"language": "en", "master_volume": 0.3},
               "context": {"core_context": 28000, "llm_context": 32000, "llm_kv_cache_type": "q8_0"},
               "chat": {"model_id": "jarvis-lite"}, "appearance": {"glow_intensity": 0.2}}
        (self.tmp / "s.json").write_text(json.dumps(old), encoding="utf-8")
        s = SettingsStore(self.tmp / "s.json").load()
        self.assertEqual(s.version, SCHEMA_VERSION)
        self.assertEqual((s.developer.llm_context_override, s.developer.last_working_context), (0, 0))
        self.assertEqual((s.general.language, s.general.master_volume, s.context.llm_kv_cache_type, s.chat.model_id,
                          s.appearance.glow_intensity), ("en", 0.3, "q8_0", "jarvis-lite", 0.2))

    def test_invalid_stored_values_sanitized(self):
        for bad in (-1, 3999, MAX_CONTEXT + 1, "big", True, 1.5, None):
            (self.tmp / "s.json").write_text(json.dumps({"developer": {"llm_context_override": bad}}))
            with _Channel("development"):
                self.assertEqual(SettingsStore(self.tmp / "s.json").load().developer.llm_context_override, 0, bad)

    def test_restored_after_restart_and_used_for_next_start(self):
        store = SettingsStore(self.tmp / "s.json")
        s = AppSettings()
        s.developer.llm_context_override = 16_000
        with _Channel("development"):
            store.save(s)
            again = store.load()
        self.assertEqual(again.developer.llm_context_override, 16_000)


# --------------------------------------------------------------------------- unchanged business rules
class UnchangedPolicyTests(ServiceHarness):
    def test_entitlement_matrix_unchanged(self):
        self.assertEqual(LIMITS[Tier.FREE].llm_context, (32000,))
        self.assertEqual(LIMITS[Tier.FREE].core_context, (28000,))
        self.assertFalse(LIMITS[Tier.FREE].context_configurable)
        for t in (Tier.PRO, Tier.MAX):
            self.assertEqual(LIMITS[t].llm_context, (32000, 48000, 64000, 98000))
            self.assertEqual(LIMITS[t].core_context, (32000, 48000))
            self.assertTrue(LIMITS[t].context_configurable)
        self.assertIsNone(LIMITS[Tier.FREE].max_installed_llms)

    def test_applying_override_leaves_core_and_tier_context_settings_alone(self):
        before = (self.settings.context.core_context, self.settings.context.llm_context,
                  self.settings.context.llm_kv_cache_type)
        self.svc.apply(self.model, 16_000)
        self.assertEqual((self.settings.context.core_context, self.settings.context.llm_context,
                          self.settings.context.llm_kv_cache_type), before)
        self.assertEqual(before, (28_000, 32_000, "f16"))

    def test_jarvis_core_does_not_import_developer_package(self):
        root = Path(__file__).resolve().parents[1] / "src/jarvisai"
        for sub in ("core", "licensing", "subscription", "voice"):
            for f in (root / sub).rglob("*.py"):
                self.assertNotIn("context_testing", f.read_text(encoding="utf-8"), str(f))

    def test_production_context_constant_unchanged(self):
        self.assertEqual(CONTEXT_TOKENS, 4096)

    def test_free_tier_is_not_granted_the_range_by_entitlements(self):
        self.assertNotIn(256000, LIMITS[Tier.FREE].llm_context)


# --------------------------------------------------------------------------- presenter / i18n
class PresenterTests(ServiceHarness):
    T = staticmethod(lambda k: DEV_EN[k])

    def test_i18n_parity(self):
        self.assertEqual(set(DEV_RU), set(DEV_EN))

    def test_card_shows_required_information(self):
        self.svc.refresh_hardware()
        vm = build_card(self.svc.view(self.model), self.T)
        text = "\n".join(vm.model_lines + vm.hardware_lines + vm.context_lines)
        for needle in ("Qwen3 4B Test", "Q4_K_M", "40 960", "RAM:", "CPU:", "4 000", "Estimated maximum",
                       "Recommended", "Selected", "Estimated memory", "CPU-only"):
            self.assertIn(needle, text)
        self.assertTrue(vm.can_apply)
        self.assertEqual([p.enabled for p in vm.presets], [True] * 8)
        self.assertEqual(vm.spin_max, MAX_CONTEXT)

    def test_unavailable_hardware_is_labelled(self):
        self.det.memory.return_value = (None, None, "ram_unavailable")
        vm = build_card(self.svc.view(self.model), self.T)
        self.assertIn("unavailable", vm.hardware_lines[0])

    def test_messages_for_all_statuses(self):
        for r in (self.svc.apply(self.model, 3000), self.svc.apply(self.model, 128_000), self.svc.apply(self.model, 8_000)):
            self.assertTrue(apply_message(r, self.T))
        with _Channel("production"):
            svc = ContextTestingService(self.settings, self.mgr, detector=self.det, capabilities=CPU_CAPS)
            self.assertIn("disabled", apply_message(svc.apply(self.model, 8000), self.T))


# --------------------------------------------------------------------------- in-flight accounting through chat_ex
class InflightTests(ServiceHarness):
    def test_chat_request_counts_as_in_flight_and_releases(self):
        seen = {}

        def fake_request(*a, **k):
            seen["inflight"] = self.mgr._inflight
            seen["ctx"] = a[1]
            raise LocalModelError("stop here")

        self.svc.apply(self.model, 16_000)
        with mock.patch.object(self.mgr, "_chat_request", side_effect=fake_request):
            with self.assertRaises(LocalModelError):
                self.mgr.chat_ex(self.model, [{"role": "user", "content": "hi"}])
        self.assertEqual((seen["inflight"], seen["ctx"]), (1, 16_000))
        self.assertEqual(self.mgr._inflight, 0)


if __name__ == "__main__":
    unittest.main()


# --------------------------------------------------------------------------- UI (static here; real Qt only when installed)
def _real_qt() -> bool:
    import importlib.util
    import sys
    mod = sys.modules.get("PySide6")
    if mod is not None:
        return not getattr(mod, "_JARVIS_FAKE", False)
    try:
        return importlib.util.find_spec("PySide6") is not None
    except (ImportError, ValueError):
        return False


class DevPanelStaticTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1] / "src/jarvisai"

    def test_ui_modules_parse_and_use_only_the_service_api(self):
        import ast
        for rel in ("ui/pages/dev_context_card.py", "ui/pages/settings_page.py", "ui/main_window.py"):
            ast.parse((self.ROOT / rel).read_text(encoding="utf-8"))
        card = (self.ROOT / "ui/pages/dev_context_card.py").read_text(encoding="utf-8")
        for call in ("self._svc.apply(", "self._svc.view(", "self._svc.refresh_hardware("):
            self.assertIn(call, card)

    def test_panel_never_runs_slow_work_on_gui_thread(self):
        card = (self.ROOT / "ui/pages/dev_context_card.py").read_text(encoding="utf-8")
        self.assertIn("QThread", card)
        self.assertNotIn("reload_with_context", card)


@unittest.skipUnless(_real_qt(), "PySide6 is not installed: real Qt widget behaviour is not exercised here")
class RealQtDevPanelTests(ServiceHarness):
    def test_panel_keeps_presets_available_above_estimate(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from jarvisai.ui.pages.dev_context_card import DevContextPanel
        app = QApplication.instance() or QApplication([])
        tr = types.SimpleNamespace(t=lambda k: DEV_EN.get(k, k))
        panel = DevContextPanel(self.svc, tr, lambda: self.model)
        for _ in range(100):
            app.processEvents()
            if panel._vm is not None and not panel._busy():
                break
            threading.Event().wait(0.02)
        self.assertIsNotNone(panel._vm)
        states = {t: b.isEnabled() for t, b in panel._preset_buttons.items()}
        self.assertTrue(states[32_000])
        self.assertTrue(states[64_000])
        panel.shutdown()
