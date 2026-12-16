"""Classification of llama-server startup failures from the REAL exit code and server log tail.

Heuristic: keyword matching on log text. The keywords reflect typical llama.cpp / ggml / Windows messages but
include Vulkan-Hpp errors for device and host memory.
"""
from __future__ import annotations

import enum
import re
from dataclasses import dataclass


class StartupFailureKind(str, enum.Enum):
    OUT_OF_MEMORY = "out_of_memory"
    CONTEXT_TOO_LARGE = "context_too_large"
    MODEL_LOAD_ERROR = "model_load_error"
    TIMEOUT = "timeout"
    PROCESS_CRASH = "process_crash"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class StartupFailure:
    kind: StartupFailureKind
    requested_context: int
    exit_code: int | None = None
    detail: str = ""


_OOM = ("out of memory", "failed to allocate", "unable to allocate", "cudamalloc failed", "bad_alloc",
        "alloc_buffer", "insufficient memory", "not enough memory", "cannot allocate memory",
        "erroroutofdevicememory", "erroroutofhostmemory", "vk_error_out_of_device_memory",
        "vk_error_out_of_host_memory")
_CTX = ("n_ctx", "context size", "context length")
_CTX_WORDS = ("too large", "exceeds", "exceed", "greater than", "not supported", "invalid")
_LOAD = ("failed to load model", "error loading model", "unknown model architecture", "invalid magic",
         "gguf_init_from_file", "failed to read", "unsupported model")
_NTSTATUS_NO_MEMORY = 0xC0000017
_NTSTATUS_COMMIT = 0xC000012D


def _tail(text: str, limit: int = 400) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[-limit:]


def classify_startup_failure(log_text: str, exit_code: int | None, *, requested_context: int,
                             timed_out: bool = False) -> StartupFailure:
    low = (log_text or "").lower()
    code = None
    if exit_code is not None:
        try:
            code = int(exit_code) & 0xFFFFFFFF
        except (TypeError, ValueError):
            code = None
    detail = _tail(log_text)
    if code in (_NTSTATUS_NO_MEMORY, _NTSTATUS_COMMIT) or any(k in low for k in _OOM):
        kind = StartupFailureKind.OUT_OF_MEMORY
    elif any(k in low for k in _CTX) and any(w in low for w in _CTX_WORDS) and "failed" in low:
        kind = StartupFailureKind.CONTEXT_TOO_LARGE
    elif any(k in low for k in _LOAD):
        kind = StartupFailureKind.MODEL_LOAD_ERROR
    elif timed_out:
        kind = StartupFailureKind.TIMEOUT
    elif code is not None and code >= 0xC0000000:
        kind = StartupFailureKind.PROCESS_CRASH
    else:
        kind = StartupFailureKind.UNKNOWN
    return StartupFailure(kind, int(requested_context), code, detail)
