"""Единый структурированный результат: {success, tool, message, data, error}.

Внутри ядра по-прежнему ходит `ToolResult` (его знают Planner, Responder и тесты). Конверт —
стабильное внешнее представление для UI, журнала активности, будущего Advanced Agent и
делегируемых моделей. Преобразование строгое: `success` равно `ToolResult.ok`, и неудача
не может быть превращена в успех (в том числе при потерянном коде ошибки).
"""
from __future__ import annotations

from typing import Any, Mapping

from jarvisai.core.types import ToolResult

UNKNOWN_ERROR = "unknown_error"


def to_envelope(tool: str, result: ToolResult) -> dict[str, Any]:
    ok = bool(result.ok)
    error: dict[str, str] | None = None
    if not ok:
        error = {"code": result.error_code or UNKNOWN_ERROR, "message": result.message or ""}
    return {
        "success": ok,
        "tool": tool,
        "message": result.message or "",
        "data": dict(result.data) if isinstance(result.data, Mapping) else {},
        "error": error,
    }


def from_envelope(env: Mapping[str, Any]) -> ToolResult:
    """Обратное преобразование; противоречивый конверт считается ошибкой, а не успехом."""
    success = env.get("success")
    err = env.get("error")
    data = env.get("data") if isinstance(env.get("data"), Mapping) else {}
    if success is True and err is None:
        return ToolResult(True, str(env.get("message", "")), dict(data))
    code = UNKNOWN_ERROR
    if isinstance(err, Mapping) and err.get("code"):
        code = str(err["code"])
    if success is True and err is not None:
        code = "inconsistent_result"
    return ToolResult(False, str(env.get("message", "")), dict(data), code)
