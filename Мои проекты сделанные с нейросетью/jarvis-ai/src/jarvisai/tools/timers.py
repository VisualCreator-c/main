"""Process-local timers driven by a monotonic clock and polled by the UI."""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from threading import Lock
from time import monotonic
from typing import Callable

from jarvisai.core.types import ToolResult

MAX_SECONDS = 7 * 24 * 3600
MAX_ACTIVE = 32


@dataclass(frozen=True)
class Timer:
    number: int
    name: str
    deadline: float


class TimerService:
    def __init__(self, clock: Callable[[], float] = monotonic):
        self._clock = clock
        self._lock = Lock()
        self._next_number = 1
        self._timers: dict[int, Timer] = {}

    def start(self, seconds: int, name_filter: str = "") -> ToolResult:
        name = name_filter.strip()
        if type(seconds) is not int or not 1 <= seconds <= MAX_SECONDS or len(name) > 60 or (name and not name.isprintable()):
            return ToolResult.failure("timer_invalid")
        with self._lock:
            now = self._clock()
            active = [timer for timer in self._timers.values() if timer.deadline > now]
            if len(active) >= MAX_ACTIVE:
                return ToolResult.failure("timer_limit")
            if name and any(timer.name.casefold() == name.casefold() for timer in active):
                return ToolResult.failure("timer_duplicate")
            number = self._next_number
            self._next_number += 1
            self._timers[number] = Timer(number, name, now + seconds)
        return ToolResult.success("timer_started", number=number, name=name, seconds=seconds)

    def inspect(self, name_filter: str = "") -> ToolResult:
        return self._select(name_filter, cancel=False)

    def cancel(self, name_filter: str = "") -> ToolResult:
        return self._select(name_filter, cancel=True)

    def _select(self, name_filter: str, *, cancel: bool) -> ToolResult:
        name = name_filter.strip().casefold()
        with self._lock:
            now = self._clock()
            matches = [timer for timer in self._timers.values() if timer.deadline > now and (
                not name or timer.name.casefold() == name or str(timer.number) == name.lstrip("№# "))]
            if not matches:
                return ToolResult.failure("timer_missing")
            if len(matches) > 1:
                return ToolResult.failure("timer_ambiguous", timers=[(timer.number, timer.name) for timer in matches])
            timer = matches[0]
            if cancel:
                del self._timers[timer.number]
        return ToolResult.success("timer_cancelled" if cancel else "timer_remaining", number=timer.number,
                                  name=timer.name, seconds=ceil(timer.deadline - now))

    def remaining(self) -> tuple[tuple[Timer, int], ...]:
        """Live timer snapshots ordered by deadline, using one clock reading."""
        with self._lock:
            now = self._clock()
            running = sorted(self._timers.values(), key=lambda timer: timer.deadline)
            return tuple((timer, ceil(timer.deadline - now)) for timer in running if timer.deadline > now)

    def expired(self) -> tuple[Timer, ...]:
        with self._lock:
            now = self._clock()
            due = tuple(timer for timer in self._timers.values() if timer.deadline <= now)
            for timer in due:
                del self._timers[timer.number]
            return due
