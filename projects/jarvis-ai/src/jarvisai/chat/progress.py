"""Qt-free helpers for download/install progress (Stage 6.4H).

Byte counters of model files exceed 2 GiB (Jarvis Pro is ≈2.5 GB).  A Qt ``Signal(int)`` is a signed
32-bit C ``int`` and raises ``OverflowError`` for such values, so progress signals must carry Python
objects (or qint64).  Values are never truncated, wrapped or clamped; only the *displayed percentage* is
clamped to 0..100.
"""
from __future__ import annotations

INT32_MAX = 2_147_483_647


def coerce_count(value: object) -> int:
    """Exact non-negative integer for a byte/unit counter; garbage (None, bool, str, negative) becomes 0."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value if value > 0 else 0


def progress_percent(done: object, total: object) -> int | None:
    """Integer percent 0..100, or ``None`` when the total is unknown (indeterminate progress)."""
    total_i = coerce_count(total)
    if total_i <= 0:
        return None
    done_i = coerce_count(done)
    return max(0, min(100, done_i * 100 // total_i))   # exact integer arithmetic, no float rounding
