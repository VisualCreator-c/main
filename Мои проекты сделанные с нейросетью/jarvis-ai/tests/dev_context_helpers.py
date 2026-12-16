"""Helpers for the developer context-testing tests: synthetic GGUF files (metadata only, sparse payload)."""
from __future__ import annotations

import struct
from pathlib import Path

from tests import sparse_file as _sparse

GIB = 1024 ** 3


def _s(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _kv(key: str, value) -> bytes:
    out = _s(key)
    if isinstance(value, bool):
        return out + struct.pack("<IB", 7, int(value))
    if isinstance(value, str):
        return out + struct.pack("<I", 8) + _s(value)
    if isinstance(value, int):
        return out + struct.pack("<II", 4, value) if value < 2 ** 32 else out + struct.pack("<IQ", 10, value)
    if isinstance(value, float):
        return out + struct.pack("<If", 6, value)
    if isinstance(value, list) and value and isinstance(value[0], str):
        return out + struct.pack("<IIQ", 9, 8, len(value)) + b"".join(_s(x) for x in value)
    if isinstance(value, list):
        return out + struct.pack("<IIQ", 9, 4, len(value)) + b"".join(struct.pack("<I", x) for x in value)
    raise TypeError(value)


def allocated_bytes(path: Path) -> int:
    """Physically allocated bytes (not the logical size); see ``tests.sparse_file``."""
    return _sparse.allocated_bytes(path)


def write_gguf(path: Path, meta: dict, *, size: int = 0, version: int = 3) -> Path:
    """GGUF header + (optionally) a logical file size ``size`` WITHOUT physical allocation.

    Production reads the size via ``stat().st_size``, so the file needs a real logical size. Large files go
    through ``sparse_file.create_sparse_file`` (verified sparse before extension; on failure it raises and
    removes the file - it never falls back to allocating gigabytes). Small files are written normally.
    """
    body = b"".join(_kv(k, v) for k, v in meta.items())
    blob = b"GGUF" + struct.pack("<I", version) + struct.pack("<QQ", 0, len(meta)) + body
    if size > len(blob):
        return _sparse.create_sparse_file(Path(path), size, header=blob)
    with open(path, "wb") as fh:
        fh.write(blob)
    return Path(path)


def qwen3_like(**over) -> dict:
    """Qwen3-4B-like metadata (28 layers, 8 KV heads, head dim 128, trained context 40960)."""
    meta = {"general.architecture": "qwen3", "general.name": "Qwen3 4B Test", "general.file_type": 15,
            "qwen3.block_count": 28, "qwen3.embedding_length": 2560, "qwen3.attention.head_count": 32,
            "qwen3.attention.head_count_kv": 8, "qwen3.attention.key_length": 128,
            "qwen3.attention.value_length": 128, "qwen3.context_length": 40960,
            "tokenizer.ggml.tokens": [f"t{i}" for i in range(300)]}
    meta.update(over)
    return meta
