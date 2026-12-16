"""Оценка оперативной памяти для GGUF-модели: веса + KV-кэш + буферы.

Архитектурные параметры в рантайме читаются из метаданных GGUF (n_layers,
n_head_kv, head_dim, context_length) — здесь только математика.
Результат — ОЦЕНКА (верхняя граница для моделей без sliding-window attention);
коэффициенты буферов эвристические и будут откалиброваны замерами на этапе 6.
"""
from __future__ import annotations

from dataclasses import dataclass

MIB = 1024 ** 2
GIB = 1024 ** 3

# байт на элемент KV-кэша в ggml (q8_0: 34 байта/32 эл., q4_0: 18 байт/32 эл.)
KV_BYTES_PER_ELEM = {"f16": 2.0, "q8_0": 34 / 32, "q4_0": 18 / 32}


@dataclass(frozen=True)
class ModelArch:
    n_layers: int
    n_kv_heads: int
    head_dim: int
    file_size_bytes: int
    max_context: int          # поддерживаемый моделью контекст (из GGUF)


@dataclass(frozen=True)
class RamEstimate:
    weights: int
    kv_cache: int
    buffers: int

    @property
    def total(self) -> int:
        return self.weights + self.kv_cache + self.buffers


def kv_cache_bytes(arch: ModelArch, n_ctx: int, kv_type: str = "f16") -> int:
    if kv_type not in KV_BYTES_PER_ELEM:
        raise ValueError(f"unsupported kv type: {kv_type}")
    per_token = 2 * arch.n_layers * arch.n_kv_heads * arch.head_dim  # K и V
    return int(per_token * n_ctx * KV_BYTES_PER_ELEM[kv_type])


def estimate_ram(arch: ModelArch, n_ctx: int, kv_type: str = "f16") -> RamEstimate:
    buffers = 256 * MIB + int(0.05 * arch.file_size_bytes)  # эвристика, см. docstring
    return RamEstimate(arch.file_size_bytes, kv_cache_bytes(arch, n_ctx, kv_type), buffers)


def context_supported(arch: ModelArch, n_ctx: int) -> tuple[bool, str]:
    if n_ctx > arch.max_context:
        return False, f"model supports up to {arch.max_context} tokens"
    return True, ""


def fit_verdict(est: RamEstimate, available_ram_bytes: int, headroom: float = 0.25) -> str:
    """'ok' — запас есть; 'tight' — впритык (предупредить); 'too_large' — не поместится."""
    if est.total > available_ram_bytes:
        return "too_large"
    if est.total > available_ram_bytes * (1.0 - headroom):
        return "tight"
    return "ok"
