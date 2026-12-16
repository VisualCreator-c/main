"""Three-valued logic for conditions that depend on what a screen shows.

* TRUE    - the sought state is positively confirmed.
* FALSE   - the opposite state, or the absence of the element, is confirmed
            by reliable evidence.
* UNKNOWN - there is not enough evidence. UNKNOWN is never FALSE: an OCR
            engine that could not read the screen proves nothing.
"""
from __future__ import annotations

from enum import Enum


class Tri(Enum):
    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"

    @classmethod
    def from_bool(cls, value: bool | None) -> "Tri":
        if value is None:
            return cls.UNKNOWN
        return cls.TRUE if value else cls.FALSE

    def to_bool(self) -> bool | None:
        """Compatibility bridge for older callers: UNKNOWN stays None."""
        return None if self is Tri.UNKNOWN else self is Tri.TRUE

    def negated(self) -> "Tri":
        if self is Tri.TRUE:
            return Tri.FALSE
        if self is Tri.FALSE:
            return Tri.TRUE
        return Tri.UNKNOWN
