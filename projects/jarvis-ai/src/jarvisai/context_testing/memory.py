"""Model-specific cache/memory estimation. No universal bytes-per-token constant: the per-token cost comes from
the GGUF metadata of the selected model (layers, KV heads, key/value lengths, hybrid/recurrent layout).

Results are ESTIMATES. Known gaps: attention-score buffers of non-flash-attention builds, SWA/MLA cache
shortcuts of specific architectures, allocator overhead. See docs/DEVELOPER_CONTEXT_TESTING.md.
"""
from __future__ import annotations

from dataclasses import dataclass

from jarvisai.context_testing.gguf_meta import BITS_PER_WEIGHT, ModelFacts
from jarvisai.models.memory_estimator import KV_BYTES_PER_ELEM, MIB

KV_PAD = 256                       # llama.cpp pads the KV size to a multiple of 256
STANDARD_ATTENTION_ARCHS = frozenset({"llama", "qwen2", "qwen3", "qwen3moe", "phi3", "olmo2", "granite"})


def padded(n_ctx: int) -> int:
    return ((int(n_ctx) + KV_PAD - 1) // KV_PAD) * KV_PAD


@dataclass(frozen=True)
class CacheRequirement:
    per_token_bytes: float
    constant_bytes: int
    attention_layers: int
    uncertain: bool
    notes: tuple[str, ...]


def cache_requirement(f: ModelFacts, kv_type: str = "f16") -> CacheRequirement | None:
    """None when the metadata is insufficient to derive any cache requirement."""
    if kv_type not in KV_BYTES_PER_ELEM:
        raise ValueError(f"unsupported kv type: {kv_type}")
    if not f.n_layers or f.kv_heads is None:
        return None
    elem = KV_BYTES_PER_ELEM[kv_type]
    notes: list[str] = []
    uncertain = f.architecture not in STANDARD_ATTENTION_ARCHS or bool(f.problems)
    if f.architecture not in STANDARD_ATTENTION_ARCHS:
        notes.append("architecture_not_in_standard_list")
    pure_recurrent = f.ssm is not None and not any(f.kv_heads) and f.full_attention_interval is None
    layers = list(range(f.n_layers))
    if f.full_attention_interval:
        attn = [l for l in layers if (l + 1) % f.full_attention_interval == 0]
        notes.append("hybrid_full_attention_interval")
    else:
        attn = [l for l in layers if f.kv_heads[l] > 0]
    per_token = 0.0
    if not pure_recurrent:
        if not f.key_length or not f.value_length:
            return None
        per_token = sum(f.kv_heads[l] * (f.key_length + f.value_length) * elem for l in attn)
    constant = 0
    if f.ssm:
        uncertain = True
        recurrent_layers = f.n_layers - len(attn) if not pure_recurrent else f.n_layers
        if "state_size" in f.ssm and f.ssm.get("inner_size") and f.ssm.get("state_size"):
            d_conv, d_in = f.ssm.get("conv_kernel") or 4, f.ssm["inner_size"]
            d_state, groups = f.ssm["state_size"], f.ssm.get("group_count") or 1
            constant = recurrent_layers * 4 * ((d_conv - 1) * (d_in + 2 * groups * d_state) + d_state * d_in)
        elif f.n_embd:
            constant = recurrent_layers * 4 * (2 * f.n_embd + f.ssm.get("rwkv_head_size", 64) * f.n_embd)
        notes.append("recurrent_state_is_constant_in_context")
    if f.sliding_window:
        if f.swa_layers:
            notes.append("sliding_window_per_layer")
        else:
            uncertain = True
            notes.append("sliding_window_upper_bound")
    if f.rope_scaling_type and f.rope_scaling_type not in ("none", ""):
        notes.append("model_declares_rope_scaling")
    return CacheRequirement(per_token, constant, len(attn), uncertain, tuple(notes))


@dataclass(frozen=True)
class MemoryEstimate:
    n_ctx: int
    gpu_layers: int
    weights_bytes: int
    kv_bytes: int
    state_bytes: int
    buffer_bytes: int
    ram_bytes: int
    vram_bytes: int
    uncertain: bool
    notes: tuple[str, ...]

    @property
    def total_bytes(self) -> int:
        return self.ram_bytes + self.vram_bytes


def _embedding_bytes(f: ModelFacts) -> int:
    bpw = BITS_PER_WEIGHT.get(f.quantization)
    if f.n_vocab and f.n_embd and bpw:
        return min(int(0.4 * f.file_size), int(f.n_vocab * f.n_embd * bpw / 8))
    return int(0.1 * f.file_size)


def estimate_memory(f: ModelFacts, n_ctx: int, *, kv_type: str = "f16", gpu_layers: int = 0,
                    n_ubatch: int = 512) -> MemoryEstimate | None:
    req = cache_requirement(f, kv_type)
    if req is None:
        return None
    ctx = padded(n_ctx)
    kv_total = int(req.per_token_bytes * ctx)
    state = req.constant_bytes
    frac = 0.0
    if gpu_layers > 0 and f.n_layers:
        frac = min(gpu_layers, f.n_layers) / f.n_layers
    layer_bytes = max(0, f.file_size - _embedding_bytes(f))
    gpu_w = int(layer_bytes * frac)
    cpu_w = f.file_size - gpu_w
    mask = ctx * n_ubatch * 4
    cpu_buf = 256 * MIB + int(0.05 * cpu_w) + mask
    gpu_buf = (256 * MIB + int(0.05 * gpu_w) + mask) if frac > 0 else 0
    gpu_kv, gpu_state = int(kv_total * frac), int(state * frac)
    if f.swa_layers and f.sliding_window and f.kv_heads and f.key_length and f.value_length:
        # b12116 keeps separate caches for local and global layers. Parallel is one.
        local_ctx = padded(min(ctx, f.sliding_window + n_ubatch))
        dtype_bytes = (f.key_length + f.value_length) * KV_BYTES_PER_ELEM[kv_type]
        layer_sizes = [heads * dtype_bytes * (local_ctx if local else ctx)
                       for heads, local in zip(f.kv_heads, f.swa_layers)]
        kv_total = int(sum(layer_sizes))
        gpu_kv = int(sum(layer_sizes[-gpu_layers:])) if gpu_layers else 0
    ram = cpu_w + (kv_total - gpu_kv) + (state - gpu_state) + cpu_buf
    vram = gpu_w + gpu_kv + gpu_state + gpu_buf
    notes = req.notes + (("partial_offload_split_is_approximate",) if frac > 0 else ())
    return MemoryEstimate(ctx, int(gpu_layers if frac > 0 else 0), f.file_size, kv_total, state, cpu_buf + gpu_buf,
                          int(ram), int(vram), req.uncertain, notes)


def max_context_fitting(f: ModelFacts, *, ram_budget: int | None, vram_budget: int | None = None, gpu_layers: int = 0,
                        kv_type: str = "f16", ceiling: int, n_ubatch: int = 512) -> int | None:
    """Largest n_ctx <= ceiling whose estimate fits the budgets (0 if nothing fits; None if not estimable)."""
    def fits(n: int) -> bool | None:
        est = estimate_memory(f, n, kv_type=kv_type, gpu_layers=gpu_layers, n_ubatch=n_ubatch)
        if est is None:
            return None
        if ram_budget is not None and est.ram_bytes > ram_budget:
            return False
        if gpu_layers > 0 and vram_budget is not None and est.vram_bytes > vram_budget:
            return False
        return True
    first = fits(KV_PAD)
    if first is None:
        return None
    if not first:
        return 0
    lo, hi = KV_PAD // KV_PAD, max(1, ceiling // KV_PAD)       # in units of KV_PAD
    if fits(hi * KV_PAD):
        return ceiling
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fits(mid * KV_PAD):
            lo = mid
        else:
            hi = mid - 1
    return lo * KV_PAD
