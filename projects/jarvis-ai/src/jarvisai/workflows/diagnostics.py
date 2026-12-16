"""Application-independent diagnostics for user-defined workflow steps.

The workflow engine reports the original command and a standard error class;
individual tools may provide extra details.  Nothing in this module depends on
which application, browser or website a user chose in their workflow.
"""
from __future__ import annotations

import re

from jarvisai.core.types import ResultStatus, ToolResult


_ERROR_TEXT = {
    ResultStatus.NOT_FOUND: "Объект или приложение не найдено",
    ResultStatus.AMBIGUOUS: "Не удалось однозначно выбрать объект",
    ResultStatus.DENIED: "Действие запрещено или недостаточно прав",
    ResultStatus.CANCELLED: "Действие отменено",
    ResultStatus.UNCONFIRMED: "Не удалось подтвердить результат действия",
    ResultStatus.UNSUPPORTED: "Действие не поддерживается в текущей среде",
    ResultStatus.INVALID: "Некорректные параметры действия",
    ResultStatus.FAILED: "Не удалось выполнить действие",
}

# Status is derived from the existing ToolResult contract. A few tool errors
# need more specific general wording; these codes are not application names.
_CODE_TEXT = {
    "timeout": "Истекло время ожидания",
    "busy": "Инструмент занят",
    "launch_failed": "Не удалось запустить приложение",
    "workflow_compile_error": "Не удалось подготовить команду",
}
_LINE_NUMBER = re.compile(r"(?:строка|шаг)\s+(\d+)\s*:", re.I)


def failure_detail(result: ToolResult) -> str:
    """Return the generic error class plus any non-redundant tool explanation."""
    headline = _CODE_TEXT.get(result.error_code or "") or _ERROR_TEXT.get(
        result.status, "Не удалось выполнить действие"
    )
    detail = str(result.message or "").strip()
    if not detail or detail.casefold() in {headline.casefold(), str(result.error_code or "").casefold()}:
        return headline
    return f"{headline}: {detail}"


def step_failure(position: int, total: int, command: str, detail: str) -> str:
    """Compose the same error shape for every workflow tool and any step count."""
    label = " ".join(str(command).split())
    if len(label) > 140:
        label = label[:137] + "…"
    return f"Шаг {position} из {total} — «{label}»: {detail}"


def failed_source_line(error: ValueError, source_lines: list[str]) -> int:
    """Extract a 0-based source index from a compiler error, else use line 1."""
    found = _LINE_NUMBER.search(str(error))
    if found:
        position = int(found[1]) - 1
        if 0 <= position < len(source_lines):
            return position
    return 0
