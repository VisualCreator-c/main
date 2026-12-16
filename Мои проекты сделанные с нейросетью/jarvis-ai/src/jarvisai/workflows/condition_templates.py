"""Pure, UI-independent templates for inserting scenario conditions.

The editor keeps the exact tariff limits; a condition inserts no more source
lines than the remaining quota. No existing lines are silently modified.
"""
from __future__ import annotations

from jarvisai.workflows.limits import counted_chars


class ConditionTemplateError(ValueError):
    def __init__(self, reason: str, available: int):
        super().__init__(reason)
        self.reason = reason
        self.available = available


def make_condition_template(current: str, maximum_lines: int, maximum_chars: int,
                            condition: str, otherwise: str, end: str) -> str:
    """Choose if/else/end (5 lines) or if/end (3 lines) without exceeding limits.

    Empty indentation is a command slot to be filled by the user. The count is
    based on physical editor lines, including an unfinished trailing blank.
    """
    current_lines = len(current.split("\n")) if current else 0
    available = max(0, maximum_lines - current_lines)
    if available < 3:
        raise ConditionTemplateError("lines", available)
    if counted_chars(condition) > maximum_chars:
        raise ConditionTemplateError("chars", available)
    if available >= 5:
        return f"{condition}\n    \n{otherwise}\n    \n{end}"
    return f"{condition}\n    \n{end}"
