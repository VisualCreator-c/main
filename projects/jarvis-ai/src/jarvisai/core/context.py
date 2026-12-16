"""Менеджер контекста с бюджетом токенов, сжатием старого и независимой полной историей.

Один класс, два независимых экземпляра: для Jarvis Core и для Local LLM.
* Активный контекст — то, что «видит» система сейчас; ограничен бюджетом.
* Полная история — отдельная сущность: каждая запись сразу уходит в history_sink
  (в будущем SQLite) и НЕ удаляется при сжатии.
* «Токен» Jarvis Core — внутренняя единица учёта (см. ApproxTokenCounter); для LLM
  позже подставляется точный счётчик из llama-server (/tokenize).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Callable, Protocol

_CYR = re.compile(r"[\u0400-\u04FF]")


class TokenCounter(Protocol):
    def count(self, text: str) -> int: ...


class ApproxTokenCounter:
    """Эвристика: кириллица токенизируется мельче, чем латиница."""

    def __init__(self, chars_per_token_latin: float = 4.0,
                 chars_per_token_cyrillic: float = 2.5) -> None:
        self._lat = chars_per_token_latin
        self._cyr = chars_per_token_cyrillic

    def count(self, text: str) -> int:
        if not text:
            return 0
        cyr = len(_CYR.findall(text))
        other = len(text) - cyr
        return max(1, math.ceil(cyr / self._cyr + other / self._lat))


@dataclass
class ContextEntry:
    role: str            # "user" | "assistant" | "action" | "summary" | "system"
    text: str
    tokens: int
    pinned: bool = False  # закреплённые записи не сжимаются (важные сведения)


Summarizer = Callable[[str, list[ContextEntry]], str]
HistorySink = Callable[[ContextEntry], None]


def extractive_summarizer(previous: str, chunk: list[ContextEntry]) -> str:
    """Дешёвое детерминированное сжатие без LLM: по строке на запись."""
    lines = [previous] if previous else []
    for e in chunk:
        t = " ".join(e.text.split())
        lines.append(f"{e.role}: {t[:160]}{'…' if len(t) > 160 else ''}")
    return "\n".join(lines)


@dataclass(frozen=True)
class ContextUsage:
    used: int          # накладные расходы + активные записи
    limit: int         # максимум окна
    reserve: int       # резерв под ответ
    overhead: int      # системные инструкции + описания инструментов

    @property
    def free_for_prompt(self) -> int:
        return max(0, self.limit - self.reserve - self.used)

    @property
    def fraction(self) -> float:
        return self.used / self.limit if self.limit else 1.0

    @property
    def over_limit(self) -> bool:
        return self.used > self.limit - self.reserve


class ContextManager:
    def __init__(self, max_tokens: int, reserve_for_output: int,
                 counter: TokenCounter | None = None,
                 summarizer: Summarizer = extractive_summarizer,
                 history_sink: HistorySink | None = None,
                 overhead_tokens: int = 0,
                 compress_threshold: float = 0.85,
                 compress_target: float = 0.60,
                 keep_recent: int = 6,
                 max_summary_fraction: float = 0.15) -> None:
        if reserve_for_output >= max_tokens:
            raise ValueError("reserve_for_output must be < max_tokens")
        self._max = max_tokens
        self._reserve = reserve_for_output
        self._counter = counter or ApproxTokenCounter()
        self._summarizer = summarizer
        self._sink = history_sink
        self._overhead = overhead_tokens
        self._thr = compress_threshold
        self._tgt = compress_target
        self._keep_recent = keep_recent
        self._max_summary_fraction = max_summary_fraction
        self._pinned: list[ContextEntry] = []
        self._summary: ContextEntry | None = None
        self._entries: list[ContextEntry] = []

    # ---- запись ----
    def add(self, role: str, text: str, pinned: bool = False) -> ContextEntry:
        entry = ContextEntry(role, text, self._counter.count(text), pinned)
        if self._sink is not None:
            self._sink(entry)  # полная история сохраняется независимо от сжатия
        (self._pinned if pinned else self._entries).append(entry)
        if self._used() > self._budget() * self._thr:
            self.compress()
        return entry

    def set_overhead(self, tokens: int) -> None:
        self._overhead = tokens
        if self._used() > self._budget() * self._thr:
            self.compress()

    def set_limit(self, max_tokens: int) -> None:
        if self._reserve >= max_tokens:
            raise ValueError("limit must exceed output reserve")
        self._max = max_tokens
        if self._used() > self._budget() * self._thr:
            self.compress()

    # ---- чтение ----
    def build(self) -> list[ContextEntry]:
        out = list(self._pinned)
        if self._summary is not None:
            out.append(self._summary)
        out.extend(self._entries)
        return out

    def usage(self) -> ContextUsage:
        return ContextUsage(self._used(), self._max, self._reserve, self._overhead)

    def clear(self) -> None:
        """Reset active in-memory conversation context without changing limits/tools."""
        self._pinned.clear()
        self._summary = None
        self._entries.clear()

    # ---- сжатие ----
    def compress(self) -> list[ContextEntry]:
        """Сворачивает старые записи в краткую сводку. Возвращает вытесненные из
        активного контекста записи (в полной истории они остаются)."""
        evicted: list[ContextEntry] = []
        keep = self._keep_recent
        # Tool descriptions and pinned instructions are fixed overhead. Compress against
        # the budget that remains after them, not against the whole model window.
        fixed = self._overhead + sum(e.tokens for e in self._pinned)
        content_budget = max(1, self._budget() - fixed)
        target = fixed + max(1, int(content_budget * self._tgt))
        while self._used() > target and len(self._entries) > 1:
            keep = max(1, min(keep, len(self._entries) - 1))
            n = len(self._entries) - keep
            chunk = self._entries[:n]
            del self._entries[:n]
            evicted.extend(chunk)
            self._fold(chunk)
            keep -= 1  # если всё ещё много — следующий проход оставит меньше свежего
        return evicted

    def _fold(self, chunk: list[ContextEntry]) -> None:
        prev = self._summary.text if self._summary else ""
        text = self._summarizer(prev, chunk)
        pinned_tokens = sum(e.tokens for e in self._pinned)
        recent_tokens = sum(e.tokens for e in self._entries)
        remaining = max(1, self._budget() - self._overhead - pinned_tokens - recent_tokens)
        # Keep summary small enough to coexist with live recent turns and tool schemas.
        cap = max(1, min(int(self._budget() * self._max_summary_fraction), int(remaining * 0.8)))
        while self._counter.count(text) > cap and len(text) > 1:
            text = text[max(1, len(text) // 5):]  # discard oldest summary material first
        self._summary = ContextEntry("summary", text, self._counter.count(text))

    def _budget(self) -> int:
        """Ёмкость под промпт (включая накладные расходы): окно минус резерв под ответ."""
        return self._max - self._reserve

    def _used(self) -> int:
        total = sum(e.tokens for e in self._pinned) + sum(e.tokens for e in self._entries)
        if self._summary is not None:
            total += self._summary.tokens
        return total + self._overhead
