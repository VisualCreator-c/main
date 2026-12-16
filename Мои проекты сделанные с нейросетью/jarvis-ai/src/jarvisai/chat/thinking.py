"""Qt-free state of the animated "<model> думает..." indicator (Stage 6.4H).

The widget owns exactly one 500 ms ``QTimer`` that calls :meth:`ThinkingDots.tick`; the cycle itself is a
pure function of the tick counter so it can be tested deterministically.
"""
from __future__ import annotations

INTERVAL_MS = 500
DOT_CYCLE = (".", "..", "...")


def thinking_text(name: str | None, base_ru: str, base_en: str, lang: str, dots: str) -> str:
    """``"<name> думает."`` ; without a usable display name: ``"Jarvis думает."`` (no internal ids shown)."""
    title = (name or "").strip() or "Jarvis"
    word = base_ru if lang == "ru" else base_en
    return f"{title} {word}{dots}"


class ThinkingDots:
    """One indicator for one generation request; the model title is captured when the request starts."""

    def __init__(self, name: str | None = None) -> None:
        self.name = (name or "").strip() or None
        self.step = 0
        self.active = False

    def start(self, name: str | None = None) -> None:
        self.name = (name or "").strip() or None
        self.step = 0
        self.active = True

    def stop(self) -> None:
        self.active = False
        self.step = 0

    @property
    def dots(self) -> str:
        return DOT_CYCLE[self.step % len(DOT_CYCLE)]

    def tick(self) -> str:
        """Advance one 500 ms step and return the new dots; no-op while inactive."""
        if self.active:
            self.step = (self.step + 1) % len(DOT_CYCLE)
        return self.dots
