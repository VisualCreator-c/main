"""Typed structures of the Stage 6.4B execution engine (UI-independent, no Qt).

Nothing here runs code. ``ExecutionApproval`` objects are created ONLY by
``approval.ApprovalAuthority`` (application code); the engine re-verifies them itself.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from jarvisai.chat.code_recognition.models import CodeLanguage, NEVER_EXECUTE_INTENTS, SourceOrigin, UserIntent

MAX_CODE_CHARS = 30_000          # same limit as the Python Runner
MAX_CODE_BYTES = 100_000         # UTF-8 bytes (4-byte characters such as emoji reach it before the char limit)
DEFAULT_TIMEOUT_S = 8.0
MAX_TIMEOUT_S = 15.0
MIN_TIMEOUT_S = 1.0
DEFAULT_OUTPUT_LIMIT = 64_000    # characters per stream
MAX_OUTPUT_LIMIT = 160_000

#: Intents for which an execution request may exist at all. None = direct user action (a button).
RUNNABLE_INTENTS = frozenset({UserIntent.CODE_SUBMITTED, UserIntent.EXECUTE_CODE, UserIntent.GENERATE_AND_EXECUTE})


class RuntimeStatus(str, Enum):
    AVAILABLE = "available"
    NOT_INSTALLED = "not_installed"            # runtime needed but not found
    INVALID = "invalid"                        # configured path is wrong / not the expected program / too old
    EXECUTION_NOT_SUPPORTED = "execution_not_supported"  # language recognised, no backend in this stage
    NOT_EXECUTABLE = "not_executable"          # markup/data/unknown: there is nothing to run


class AuthorizationState(str, Enum):
    """Informational only. The engine NEVER takes its decision from this field."""
    NOT_REQUESTED = "not_requested"
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"


class ErrorCode(str, Enum):
    ENTITLEMENT_DENIED = "entitlement_denied"
    NOT_AUTHORIZED = "not_authorized"          # approval missing / forged / expired / reused / mismatched
    INTENT_BLOCKED = "intent_blocked"          # explain / review / debug / ambiguous / ordinary chat ...
    UNSUPPORTED_LANGUAGE = "unsupported_language"
    RUNTIME_MISSING = "runtime_missing"
    RUNTIME_INVALID = "runtime_invalid"
    EMPTY_CODE = "empty_code"
    CODE_TOO_LARGE = "code_too_large"
    INVALID_SYNTAX = "invalid_syntax"
    RESTRICTED_FEATURE = "restricted_feature"  # Python runner AST guard refused the code
    INVALID_WORKSPACE = "invalid_workspace"
    DUPLICATE = "duplicate_execution"
    BUSY = "busy"
    SPAWN_FAILED = "spawn_failed"
    ISOLATION_FAILED = "isolation_failed"
    RUNTIME_ERROR = "runtime_error"            # the program itself failed (exception / non-zero exit)
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    INTERNAL = "internal_error"


class ExecutionStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"          # ran, but raised / exited non-zero
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    REJECTED = "rejected"      # never started: authorization / validation / runtime / duplicate
    ERROR = "error"            # engine-side failure while starting or supervising


@dataclass(frozen=True)
class RuntimeInfo:
    """What the registry knows about the runtime for one language."""
    runtime_id: str                       # "python" | "node" | ... (matches CodeBlock.runtime_name where possible)
    language: CodeLanguage
    status: RuntimeStatus
    executable: str | None = None
    version: str | None = None
    detail: str = ""
    can_execute: bool = False             # True only when AVAILABLE and a backend exists
    limitations: tuple[str, ...] = ()     # honest list of what is NOT enforced

    def __post_init__(self) -> None:
        if self.can_execute and self.status is not RuntimeStatus.AVAILABLE:
            raise ValueError("can_execute requires an AVAILABLE runtime")


@dataclass(frozen=True)
class ValidationOutcome:
    ok: bool
    code: ErrorCode | None = None
    message: str = ""
    line: int | None = None
    column: int | None = None
    validator: str = ""


@dataclass(frozen=True)
class ExecutionRequest:
    """One concrete request to run one code block. Immutable; identity is the fingerprint."""
    code: str
    language: CodeLanguage
    message_id: str
    origin: SourceOrigin
    runtime: str | None = None            # runtime id the caller expects; verified against the registry
    workspace: Path | None = None         # BASE directory; each run gets its own unique sub-directory
    timeout_s: float = DEFAULT_TIMEOUT_S
    output_limit: int = DEFAULT_OUTPUT_LIMIT
    intent: UserIntent | None = None      # 6.4A intent when known; None = explicit user action
    block_index: int = 0
    authorization_state: AuthorizationState = AuthorizationState.NOT_REQUESTED  # informational ONLY
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def __post_init__(self) -> None:
        if not isinstance(self.code, str):
            raise TypeError("code must be str")
        if not isinstance(self.language, CodeLanguage):
            raise TypeError("language must be a CodeLanguage")
        if not isinstance(self.origin, SourceOrigin):
            raise TypeError("origin must be a SourceOrigin")
        if not str(self.message_id).strip():
            raise ValueError("message_id is required")
        if isinstance(self.timeout_s, bool) or not isinstance(self.timeout_s, (int, float)) or self.timeout_s <= 0:
            raise ValueError("timeout_s must be a positive number")
        if isinstance(self.output_limit, bool) or not isinstance(self.output_limit, int) or self.output_limit <= 0:
            raise ValueError("output_limit must be a positive integer")
        if self.workspace is not None and not isinstance(self.workspace, Path):
            object.__setattr__(self, "workspace", Path(self.workspace))

    @property
    def effective_timeout(self) -> float:
        return max(MIN_TIMEOUT_S, min(float(self.timeout_s), MAX_TIMEOUT_S))

    @property
    def effective_output_limit(self) -> int:
        return max(1_000, min(int(self.output_limit), MAX_OUTPUT_LIMIT))

    @property
    def code_sha256(self) -> str:
        return hashlib.sha256(self.code.encode("utf-8", "surrogatepass")).hexdigest()

    @property
    def fingerprint(self) -> str:
        """Hash of everything an approval is bound to. Timeout/limits/workspace are NOT part of it
        (they can only tighten via clamping and are not what the user reviewed)."""
        payload = json.dumps({"code": self.code_sha256, "language": self.language.value, "message": self.message_id,
                              "origin": self.origin.value, "runtime": self.runtime or "",
                              "intent": self.intent.value if self.intent else "", "block": self.block_index},
                             sort_keys=True, ensure_ascii=True)
        return hashlib.sha256(payload.encode("ascii")).hexdigest()

    @classmethod
    def from_code_block(cls, block, *, message_id: str, origin: SourceOrigin, intent: UserIntent | None = None,
                        **kwargs) -> "ExecutionRequest":
        """Build a request from a Stage 6.4A ``CodeBlock`` (exact source, no normalisation)."""
        return cls(code=block.source, language=block.language, message_id=message_id, origin=origin,
                   runtime=block.runtime_name, intent=intent, block_index=block.index, **kwargs)


@dataclass(frozen=True)
class ExecutionApproval:
    """Application-issued approval bound to ONE request fingerprint. Not constructible in a useful
    way by anyone else: ``signature`` is an HMAC under a per-process secret."""
    approval_id: str
    fingerprint: str
    issued_at: float
    expires_at: float
    signature: str
    origin: SourceOrigin
    granted_by: str = "user_confirmation"


@dataclass(frozen=True)
class RuntimeErrorDetail:
    code: ErrorCode
    message: str
    line: int | None = None
    column: int | None = None


@dataclass(frozen=True)
class PreparedExecution:
    """Output of ``prepare()``: validated, not yet authorized/run."""
    execution_id: str
    request: ExecutionRequest
    runtime: RuntimeInfo
    validation: ValidationOutcome
    entitlement_ok: bool
    problems: tuple[RuntimeErrorDetail, ...] = ()

    @property
    def ready(self) -> bool:
        return not self.problems


@dataclass(frozen=True)
class ExecutionResult:
    execution_id: str
    request_id: str
    status: ExecutionStatus
    success: bool
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    duration_s: float = 0.0
    timed_out: bool = False
    cancelled: bool = False
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    error: RuntimeErrorDetail | None = None
    runtime_id: str = ""
    runtime_version: str | None = None
    workspace_cleaned: bool | None = None  # None = no workspace was created
    started: bool = False                  # False for every rejection

    def __post_init__(self) -> None:
        if self.success and self.status is not ExecutionStatus.SUCCESS:
            raise ValueError("success requires SUCCESS status")
