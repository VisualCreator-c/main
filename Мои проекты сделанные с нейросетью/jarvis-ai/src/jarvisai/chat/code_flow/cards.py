"""Execution card model for the AI chat (Stage 6.4C). No Qt.

A card is the persistent, UI-independent record of one code block shown in the conversation. It stores
metadata and (size-limited, redacted) results. It never stores environment variables or approvals.
"""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from enum import Enum
from typing import Any

MAX_STORED_CODE = 30_000
MAX_STORED_OUTPUT = 16_000          # characters per stream kept in history (engine limit is larger)
MAX_STORED_MESSAGE = 400


class CardState(str, Enum):
    DETECTED = "detected"                              # code found, still being checked
    WAITING_CLARIFICATION = "waiting_clarification"
    RUNTIME_UNAVAILABLE = "runtime_unavailable"        # interpreter missing / language not executable
    VALIDATION_FAILED = "validation_failed"
    DENIED = "denied"                                  # entitlement denied
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    EXPIRED = "expired"                                # confirmation window passed / stale after restart
    INTERRUPTED = "interrupted"                        # was running when the application stopped
    REJECTED = "rejected"                              # engine refused (approval, busy, duplicate, ...)


#: States that can never turn into an execution any more.
TERMINAL_STATES = frozenset(CardState) - {CardState.AWAITING_CONFIRMATION, CardState.RUNNING, CardState.DETECTED}

_SECRET_NAME = re.compile(r"(?i)(key|token|secret|passw|pwd|credential|auth|license|licence|signature)")
_SECRET_PATTERNS = (
    re.compile(r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|secret|password|passwd|pwd|token)\b(\s*[=:]\s*)([^\s'\"]{4,})"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.DOTALL),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
)


def _env_secret_values() -> list[str]:
    out = []
    for name, value in os.environ.items():
        if _SECRET_NAME.search(name) and len(value) >= 8:
            out.append(value)
    return sorted(set(out), key=len, reverse=True)[:50]


def redact(text: str) -> str:
    """Remove obvious secrets (known patterns and values of secret-looking environment variables)."""
    value = str(text or "")
    for secret in _env_secret_values():
        if secret in value:
            value = value.replace(secret, "[скрыто]")
    value = _SECRET_PATTERNS[0].sub(lambda m: f"{m.group(1)}{m.group(2)}[скрыто]", value)
    for pattern in _SECRET_PATTERNS[1:]:
        value = pattern.sub("[скрыто]", value)
    return value


def clip(text: str, limit: int) -> tuple[str, bool]:
    value = str(text or "")
    if len(value) <= limit:
        return value, False
    return value[:limit], True


@dataclass
class ExecutionCard:
    card_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    anchor_id: int | None = None            # chat message row this card follows
    seq: int = 0
    message_id: str = ""                    # id bound into the execution fingerprint
    request_id: str = ""
    origin: str = "user"                    # "user" | "ai_generated"
    language: str = "unknown"               # CodeLanguage value
    language_label: str = ""
    runtime_id: str = ""
    runtime_status: str = ""                # RuntimeStatus value
    runtime_version: str = ""
    validation_ok: bool | None = None
    validation_message: str = ""
    validation_line: int | None = None
    code: str = ""
    code_sha256: str = ""
    state: CardState = CardState.DETECTED
    error_code: str = ""
    error_note: str = ""
    stdout: str = ""
    stderr: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    exit_code: int | None = None
    duration_s: float | None = None
    timed_out: bool = False
    cancelled: bool = False
    cancel_reason: str = ""                 # "declined" | "user" | "shutdown" | ""
    execution_id: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    expires_at: float | None = None

    # ------------------------------------------------------------------ serialisation
    def to_json(self) -> str:
        data = asdict(self)
        data["state"] = self.state.value
        data["code"], _ = clip(self.code, MAX_STORED_CODE)
        data["stdout"], cut_out = clip(redact(self.stdout), MAX_STORED_OUTPUT)
        data["stderr"], cut_err = clip(redact(self.stderr), MAX_STORED_OUTPUT)
        data["stdout_truncated"] = bool(self.stdout_truncated or cut_out)
        data["stderr_truncated"] = bool(self.stderr_truncated or cut_err)
        data["validation_message"], _ = clip(redact(self.validation_message), MAX_STORED_MESSAGE)
        data["error_note"], _ = clip(redact(self.error_note), MAX_STORED_MESSAGE)
        return json.dumps(data, ensure_ascii=False)

    @classmethod
    def from_json(cls, payload: str) -> "ExecutionCard":
        raw = json.loads(payload)
        if not isinstance(raw, dict):
            raise ValueError("card payload must be an object")
        known = {f.name for f in fields(cls)}
        values: dict[str, Any] = {k: v for k, v in raw.items() if k in known}
        try:
            values["state"] = CardState(values.get("state", CardState.DETECTED.value))
        except ValueError:
            values["state"] = CardState.INTERRUPTED
        return cls(**values)

    def snapshot(self) -> "ExecutionCard":
        return ExecutionCard(**{f.name: getattr(self, f.name) for f in fields(self)})
