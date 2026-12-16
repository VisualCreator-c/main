"""Effective context limits for the selected model on the detected hardware and the installed runtime."""
from __future__ import annotations

from dataclasses import dataclass

from jarvisai.chat.generation import CONTEXT_TOKENS
from jarvisai.context_testing.gguf_meta import ModelFacts
from jarvisai.context_testing.hardware import HardwareInfo
from jarvisai.context_testing.memory import estimate_memory, max_context_fitting
from jarvisai.models.memory_estimator import GIB, MIB

from jarvisai.settings.schema import MAX_DEV_CONTEXT as MAX_CONTEXT, MIN_DEV_CONTEXT as MIN_CONTEXT
PRESETS = (4_000, 8_000, 16_000, 32_000, 64_000, 128_000, 192_000, 256_000)
DEFAULT_CONTEXT = CONTEXT_TOKENS          # conservative fallback when the usable limit is unknown
SAFE_FACTOR = 0.85                        # extra margin for the "recommended" bound (estimates are uncertain)
_GPU_TOKENS = ("cuda", "vulkan", "hip", "sycl", "opencl", "rocm", "metal")


@dataclass(frozen=True)
class RuntimeCapabilities:
    build: str
    backends: tuple[str, ...]
    gpu_offload: bool


def detect_runtime_capabilities(asset_name: str) -> RuntimeCapabilities:
    low = (asset_name or "").lower()
    gpu = tuple(t for t in _GPU_TOKENS if t in low)
    return RuntimeCapabilities(asset_name or "unknown", gpu or ("cpu",), bool(gpu))


@dataclass(frozen=True)
class PresetState:
    tokens: int
    label: str
    enabled: bool
    reason: str | None
    risky: bool


@dataclass(frozen=True)
class ContextLimits:
    model_inspected: bool
    model_max: int | None
    hardware_max: int | None
    recommended_max: int | None
    effective_max: int
    recommended: int | None
    fits_minimum: bool
    limiting_factor: str               # none | model | memory | unknown_model | not_estimable
    memory_known: bool
    uncertain: bool
    gpu_layers: int
    gpu_note: str
    reserve_bytes: int | None
    budget_bytes: int | None
    presets: tuple[PresetState, ...]
    notes: tuple[str, ...]


def _floor_k(n: int) -> int:
    return (n // 1000) * 1000


def preset_label(tokens: int) -> str:
    return f"{tokens // 1000}K"


def _cap(limit: int, ceiling: int) -> int:
    return ceiling if limit >= ceiling else _floor_k(limit)


def _presets(effective: int, recommended_max: int | None, model_max: int | None, inspected: bool) -> tuple[PresetState, ...]:
    out = []
    for p in PRESETS:
        ok = inspected and p <= effective
        reason = None if ok else ("unknown_model" if not inspected else
                                  "model_limit" if model_max is not None and p > model_max else "memory")
        out.append(PresetState(p, preset_label(p), ok, reason,
                               bool(ok and recommended_max is not None and p > recommended_max)))
    return tuple(out)


def _plan_offload(f: ModelFacts, caps: RuntimeCapabilities, hw: HardwareInfo, ram_budget: int | None,
                  ceiling: int, kv_type: str) -> tuple[int, str]:
    if not caps.gpu_offload:
        return 0, "runtime_cpu_only"
    gpu = hw.primary_gpu
    if gpu is None or gpu.vram_free is None:
        return 0, "vram_unknown"
    vram_budget = max(0, int(gpu.vram_free * 0.9) - 512 * MIB)
    best_layers, best_ctx = 0, max_context_fitting(f, ram_budget=ram_budget, ceiling=ceiling, kv_type=kv_type) or 0
    for layers in range(f.n_layers or 0, 0, -1):
        ctx = max_context_fitting(f, ram_budget=ram_budget, vram_budget=vram_budget, gpu_layers=layers,
                                  kv_type=kv_type, ceiling=ceiling) or 0
        if ctx > best_ctx or (ctx == best_ctx and ctx > 0 and layers > best_layers):
            best_layers, best_ctx = layers, ctx
    return best_layers, "gpu_offload_planned" if best_layers else "gpu_offload_not_beneficial"


def compute_limits(facts: ModelFacts | None, hw: HardwareInfo, caps: RuntimeCapabilities, *, kv_type: str = "f16",
                   server_resident_bytes: int = 0, gpu_layer_target: int | None = None) -> ContextLimits:
    if facts is None:
        return ContextLimits(False, None, None, None, 0, None, False, "unknown_model", hw.ram_total is not None,
                             True, 0, "model_not_inspected", None, None, _presets(0, None, None, False), ())
    notes: list[str] = list(facts.problems)
    model_max = facts.context_length
    if model_max is None:
        ceiling, factor0 = DEFAULT_CONTEXT, "unknown_model_limit"
        notes.append("model_context_unknown_limited_to_default")
    else:
        ceiling, factor0 = min(MAX_CONTEXT, model_max), "model" if model_max < MAX_CONTEXT else "none"
    total, avail = hw.ram_total, hw.ram_available
    reserve = budget = None
    ram_hard = ram_safe = None
    if avail is not None:
        usable = avail + max(0, server_resident_bytes)          # a reload frees the running server first
        if total is not None:
            usable = min(usable, total)
        reserve = max(2 * GIB, int(0.10 * total)) if total is not None else 2 * GIB
        ram_hard = max(0, usable - reserve)
        ram_safe = int(ram_hard * SAFE_FACTOR)
        budget = ram_hard
    memory_known = ram_hard is not None
    if gpu_layer_target is None:
        gpu_layers, gpu_note = _plan_offload(facts, caps, hw, ram_hard, ceiling, kv_type) if memory_known else (
            0, "ram_unknown")
    else:
        gpu_layers = gpu_layer_target
        gpu_note = "gpu_offload_planned" if gpu_layers else "runtime_cpu_only"
    vram_budget = None
    gpu = hw.primary_gpu
    if gpu_layers and gpu and gpu.vram_free is not None:
        vram_budget = max(0, int(gpu.vram_free * 0.9) - 512 * MIB)
    if not memory_known:
        hw_max = hw_safe = None
        notes.append("ram_unknown_values_unverified")
        effective = ceiling
        recommended_max = min(ceiling, DEFAULT_CONTEXT)
        uncertain, factor = True, factor0
    else:
        hard = max_context_fitting(facts, ram_budget=ram_hard, vram_budget=vram_budget, gpu_layers=gpu_layers,
                                   kv_type=kv_type, ceiling=ceiling)
        safe = max_context_fitting(facts, ram_budget=ram_safe,
                                   vram_budget=int(vram_budget * SAFE_FACTOR) if vram_budget is not None else None,
                                   gpu_layers=gpu_layers, kv_type=kv_type, ceiling=ceiling)
        if hard is None:
            effective = recommended_max = min(ceiling, DEFAULT_CONTEXT)
            hw_max = hw_safe = None
            factor, uncertain = "not_estimable", True
            notes.append("cache_requirement_not_derivable")
        else:
            hw_max, hw_safe = hard, safe or 0
            effective, recommended_max = _cap(hard, ceiling), _cap(hw_safe, ceiling)
            factor = factor0 if hard >= ceiling else "memory"
            est = estimate_memory(facts, max(MIN_CONTEXT, min(effective, ceiling)), kv_type=kv_type, gpu_layers=gpu_layers)
            uncertain = bool(est and est.uncertain)
    recommended = max((p for p in PRESETS if p <= recommended_max and p <= effective), default=None)
    fits_min = effective >= MIN_CONTEXT
    if not fits_min:
        recommended = None
    return ContextLimits(True, model_max, hw_max, recommended_max, effective, recommended, fits_min, factor,
                         memory_known, uncertain, gpu_layers, gpu_note, reserve, budget,
                         _presets(effective, recommended_max, model_max, True), tuple(notes))
