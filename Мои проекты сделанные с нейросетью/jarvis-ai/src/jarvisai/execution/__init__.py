"""Stage 6.4B - code execution engine (UI-independent, no Qt). See docs/STAGE_6_4B_EXECUTION_ENGINE.md.

Not a sandbox. Every execution needs an application-issued, request-bound, single-use approval.
"""
from .approval import ApprovalAuthority, ApprovalError
from .backends import (NodeBackend, PythonBackend, RuntimeBackend, RuntimeRegistry, UnsupportedBackend)
from .engine import CODE_EXEC_TOOL_ID, ExecutionConfig, ExecutionEngine, ExecutionHandle
from .models import (AuthorizationState, ErrorCode, ExecutionApproval, ExecutionRequest, ExecutionResult,
                     ExecutionStatus, PreparedExecution, RuntimeErrorDetail, RuntimeInfo, RuntimeStatus,
                     ValidationOutcome)

__all__ = [
    "ApprovalAuthority", "ApprovalError", "AuthorizationState", "CODE_EXEC_TOOL_ID", "ErrorCode", "ExecutionApproval",
    "ExecutionConfig", "ExecutionEngine", "ExecutionHandle", "ExecutionRequest", "ExecutionResult", "ExecutionStatus",
    "NodeBackend", "PreparedExecution", "PythonBackend", "RuntimeBackend", "RuntimeErrorDetail", "RuntimeInfo",
    "RuntimeRegistry", "RuntimeStatus", "UnsupportedBackend", "ValidationOutcome",
]
