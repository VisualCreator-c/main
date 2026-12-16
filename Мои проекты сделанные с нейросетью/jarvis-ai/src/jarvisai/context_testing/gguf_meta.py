"""Minimal GGUF (v2/v3) metadata reader: header + key/value block only, never tensor data.

Large arrays (tokenizer vocabularies) are skipped; only their length is recorded. Numeric per-layer arrays for
whitelisted keys (``*.attention.head_count_kv``, ``*.attention.head_count``) are kept.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path

MAX_KV = 100_000
MAX_STRING = 256 * 1024 * 1024
KEEP_STRING_BYTES = 4096
KEEP_ARRAY_MAX = 4096
_SCALARS = {0: ("<B", 1), 1: ("<b", 1), 2: ("<H", 2), 3: ("<h", 2), 4: ("<I", 4), 5: ("<i", 4), 6: ("<f", 4),
            7: ("<?", 1), 10: ("<Q", 8), 11: ("<q", 8), 12: ("<d", 8)}
_KEEP_ARRAY_SUFFIXES = (".attention.head_count_kv", ".attention.head_count", ".attention.sliding_window_pattern")

FILE_TYPES = {0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 7: "Q8_0", 8: "Q5_0", 9: "Q5_1", 10: "Q2_K",
              11: "Q3_K_S", 12: "Q3_K_M", 13: "Q3_K_L", 14: "Q4_K_S", 15: "Q4_K_M", 16: "Q5_K_S", 17: "Q5_K_M",
              18: "Q6_K", 19: "IQ2_XXS", 20: "IQ2_XS", 21: "Q2_K_S", 22: "IQ3_XS", 23: "IQ3_XXS", 24: "IQ1_S",
              25: "IQ4_NL", 26: "IQ3_S", 27: "IQ3_M", 28: "IQ2_S", 29: "IQ2_M", 30: "IQ4_XS", 31: "IQ1_M",
              32: "BF16", 36: "TQ1_0", 37: "TQ2_0", 38: "MXFP4"}
# Approximate bits per weight; used only to size the embedding table when estimating partial offload.
BITS_PER_WEIGHT = {"F32": 32.0, "F16": 16.0, "BF16": 16.0, "Q8_0": 8.5, "Q6_K": 6.56, "Q5_K_M": 5.7, "Q5_K_S": 5.5,
                   "Q5_0": 5.5, "Q5_1": 6.0, "Q4_K_M": 4.85, "Q4_K_S": 4.6, "Q4_0": 4.5, "Q4_1": 5.0,
                   "Q3_K_M": 3.9, "Q3_K_S": 3.5, "Q3_K_L": 4.3, "Q2_K": 2.6}


class GgufError(ValueError):
    """The file is not a readable GGUF v2/v3 container."""


class _Reader:
    def __init__(self, fh, size: int) -> None:
        self.fh, self.size = fh, size

    def read(self, n: int) -> bytes:
        data = self.fh.read(n)
        if len(data) != n:
            raise GgufError("GGUF file is truncated")
        return data

    def skip(self, n: int) -> None:
        if n < 0 or self.fh.tell() + n > self.size:
            raise GgufError("GGUF file is truncated")
        self.fh.seek(n, os.SEEK_CUR)

    def scalar(self, vtype: int):
        fmt, width = _SCALARS[vtype]
        return struct.unpack(fmt, self.read(width))[0]

    def u64(self) -> int:
        return struct.unpack("<Q", self.read(8))[0]

    def string(self, keep: bool = True) -> str | None:
        n = self.u64()
        if n > MAX_STRING:
            raise GgufError("GGUF string length is implausible")
        if keep and n <= KEEP_STRING_BYTES:
            return self.read(n).decode("utf-8", errors="replace")
        self.skip(n)
        return None


def _skip_value(r: _Reader, vtype: int) -> None:
    if vtype in _SCALARS:
        r.skip(_SCALARS[vtype][1])
    elif vtype == 8:
        r.string(keep=False)
    elif vtype == 9:
        etype = struct.unpack("<I", r.read(4))[0]
        count = r.u64()
        if etype in _SCALARS:
            r.skip(count * _SCALARS[etype][1])
        else:
            for _ in range(count):
                _skip_value(r, etype)
    else:
        raise GgufError(f"unknown GGUF value type {vtype}")


@dataclass(frozen=True)
class GgufHeader:
    version: int
    tensor_count: int
    metadata: dict
    array_lengths: dict
    file_size: int


def read_gguf_metadata(path: str | Path) -> GgufHeader:
    p = Path(path)
    try:
        size = p.stat().st_size
        fh = p.open("rb")
    except OSError as exc:
        raise GgufError(f"cannot open model file: {exc}") from exc
    with fh:
        r = _Reader(fh, size)
        if r.read(4) != b"GGUF":
            raise GgufError("not a GGUF file (bad magic)")
        version = struct.unpack("<I", r.read(4))[0]
        if version not in (2, 3):
            raise GgufError(f"unsupported GGUF version {version}")
        tensors, kv_count = r.u64(), r.u64()
        if kv_count > MAX_KV:
            raise GgufError("GGUF metadata count is implausible")
        meta: dict = {}
        lengths: dict = {}
        for _ in range(kv_count):
            key = r.string() or ""
            vtype = struct.unpack("<I", r.read(4))[0]
            if vtype == 9:
                etype = struct.unpack("<I", r.read(4))[0]
                count = r.u64()
                lengths[key] = count
                if (etype in _SCALARS and etype not in (6, 12, 7) and key.endswith(_KEEP_ARRAY_SUFFIXES)
                        and count <= KEEP_ARRAY_MAX):
                    meta[key] = [r.scalar(etype) for _ in range(count)]
                elif etype in _SCALARS:
                    r.skip(count * _SCALARS[etype][1])
                else:
                    for _ in range(count):
                        _skip_value(r, etype)
            elif vtype == 8:
                meta[key] = r.string()
            elif vtype in _SCALARS:
                meta[key] = r.scalar(vtype)
            else:
                raise GgufError(f"unknown GGUF value type {vtype}")
        return GgufHeader(version, tensors, meta, lengths, size)


@dataclass(frozen=True)
class ModelFacts:
    architecture: str
    name: str | None
    quantization: str
    file_type: int | None
    file_size: int
    n_layers: int | None
    n_embd: int | None
    n_head: int | None
    kv_heads: tuple[int, ...] | None        # per layer
    key_length: int | None
    value_length: int | None
    context_length: int | None
    rope_scaling_type: str | None
    rope_scaling_factor: float | None
    rope_original_context: int | None
    rope_freq_base: float | None
    sliding_window: int | None
    full_attention_interval: int | None
    ssm: dict | None
    n_vocab: int | None
    problems: tuple[str, ...] = ()
    swa_layers: tuple[bool, ...] = ()


def _int(v) -> int | None:
    return int(v) if isinstance(v, int) and not isinstance(v, bool) else None


def facts_from_header(h: GgufHeader) -> ModelFacts:
    m = h.metadata
    arch = m.get("general.architecture")
    if not isinstance(arch, str) or not arch:
        raise GgufError("GGUF has no general.architecture")
    g = lambda suffix: m.get(f"{arch}.{suffix}")  # noqa: E731
    problems: list[str] = []
    n_layers, n_embd = _int(g("block_count")), _int(g("embedding_length"))
    heads = g("attention.head_count")
    n_head = max(heads) if isinstance(heads, list) and heads else _int(heads)
    kvh = g("attention.head_count_kv")
    kv_heads: tuple[int, ...] | None = None
    if n_layers:
        if isinstance(kvh, list) and len(kvh) == n_layers:
            kv_heads = tuple(int(x) for x in kvh)
        elif _int(kvh) is not None:
            kv_heads = (int(kvh),) * n_layers
        elif isinstance(heads, list) and len(heads) == n_layers:
            kv_heads = tuple(int(x) for x in heads)
            problems.append("kv_heads_missing_assumed_equal_to_heads")
        elif n_head:
            kv_heads = (n_head,) * n_layers
            problems.append("kv_heads_missing_assumed_equal_to_heads")
    klen = _int(g("attention.key_length")) or (n_embd // n_head if n_embd and n_head else None)
    vlen = _int(g("attention.value_length")) or klen
    ctx = _int(g("context_length"))
    if ctx is None:
        problems.append("context_length_missing")
    ft = _int(m.get("general.file_type"))
    quant = FILE_TYPES.get(ft, f"unknown(file_type={ft})") if ft is not None else "unknown"
    ssm = None
    if g("ssm.state_size") is not None or g("ssm.inner_size") is not None:
        ssm = {"conv_kernel": _int(g("ssm.conv_kernel")), "inner_size": _int(g("ssm.inner_size")),
               "state_size": _int(g("ssm.state_size")), "group_count": _int(g("ssm.group_count")) or 1}
    elif arch.startswith(("rwkv", "arwkv")):
        ssm = {"rwkv_head_size": _int(g("wkv.head_size")) or 64}
    swa_layers = ()
    window = _int(g("attention.sliding_window"))
    if arch == "gemma3" and n_layers and window:
        pattern = g("attention.sliding_window_pattern")
        if isinstance(pattern, list) and len(pattern) == n_layers and all(type(x) is bool for x in pattern):
            swa_layers = tuple(pattern)
        else:
            period = 6 if pattern is None else _int(pattern)
            if period and period > 0:
                swa_layers = tuple((layer + 1) % period != 0 for layer in range(n_layers))
    factor = g("rope.scaling.factor")
    base = g("rope.freq_base")
    return ModelFacts(
        architecture=arch, name=m.get("general.name") if isinstance(m.get("general.name"), str) else None,
        quantization=quant, file_type=ft, file_size=h.file_size, n_layers=n_layers, n_embd=n_embd, n_head=n_head,
        kv_heads=kv_heads, key_length=klen, value_length=vlen, context_length=ctx,
        rope_scaling_type=g("rope.scaling.type") if isinstance(g("rope.scaling.type"), str) else None,
        rope_scaling_factor=float(factor) if isinstance(factor, (int, float)) else None,
        rope_original_context=_int(g("rope.scaling.original_context_length")),
        rope_freq_base=float(base) if isinstance(base, (int, float)) else None,
        sliding_window=window,
        full_attention_interval=_int(g("full_attention_interval")), ssm=ssm,
        n_vocab=_int(g("vocab_size")) or h.array_lengths.get("tokenizer.ggml.tokens"),
        problems=tuple(problems), swa_layers=swa_layers)


def read_model_facts(path: str | Path) -> ModelFacts:
    return facts_from_header(read_gguf_metadata(path))
