"""ExecutionEngine: validation, authorization, supervised execution, cancellation, results.

Stage 6.4B. UI-independent. No automatic execution exists in this stage: EVERY run needs an
application-issued ``ExecutionApproval`` bound to the exact request, for user and AI code alike.
The engine re-checks everything itself and never trusts caller-supplied flags.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Protocol

from jarvisai.chat.code_recognition.models import CodeLanguage, NEVER_EXECUTE_INTENTS, SourceOrigin

from .approval import ApprovalAuthority, ApprovalError
from .backends import BackendOutcome, RuntimeRegistry
from .models import (MAX_CODE_BYTES, MAX_CODE_CHARS, ErrorCode, ExecutionApproval, ExecutionRequest, ExecutionResult,
                     ExecutionStatus, PreparedExecution, RuntimeErrorDetail, RuntimeInfo, RuntimeStatus,
                     ValidationOutcome)
from .workspace import WorkspaceError, cleanup_run_dir, create_run_dir, validate_base

#: Existing CODE_EXEC tool (permission ``code.exec``, minimum plan PRO). Both languages reuse it:
#: no new tool, no new paid limitation is invented.
CODE_EXEC_TOOL_ID = "code.run_python"


class EntitlementGate(Protocol):
    """Satisfied by ``jarvisai.entitlements.service.EntitlementService``."""
    def check_tool(self, tool_id: str) -> Any: ...


@dataclass(frozen=True)
class ExecutionConfig:
    workspace_base: Path
    forbidden_roots: tuple[Path, ...] = ()      # chat history, licensing DB, settings, model dirs ...
    max_concurrent: int = 1
    result_history: int = 20
    python_path: str | None = None
    node_path: str | None = None
    approval_ttl_s: float = 300.0


class ExecutionHandle:
    """Runs ``execute`` on a worker thread so a UI can cancel while it runs."""
    def __init__(self, engine: "ExecutionEngine", execution_id: str, target, approval) -> None:
        self.execution_id = execution_id
        self._engine = engine
        self._result: ExecutionResult | None = None
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(target, approval), daemon=True,
                                        name=f"jarvis-exec-{execution_id[:8]}")
        self._thread.start()

    def _run(self, target, approval) -> None:
        try:
            self._result = self._engine.execute(target, approval, execution_id=self.execution_id)
        finally:
            self._done.set()

    def cancel(self) -> bool:
        return self._engine.cancel(self.execution_id)

    def wait(self, timeout: float | None = None) -> bool:
        return self._done.wait(timeout)

    @property
    def result(self) -> ExecutionResult | None:
        return self._result


class ExecutionEngine:
    def __init__(self, entitlements: EntitlementGate, config: ExecutionConfig, *,
                 registry: RuntimeRegistry | None = None, approvals: ApprovalAuthority | None = None) -> None:
        if entitlements is None or not hasattr(entitlements, "check_tool"):
            raise TypeError("an EntitlementService is required: execution cannot bypass entitlements")
        self._ent = entitlements
        self.config = config
        self.registry = registry or RuntimeRegistry(python_path=config.python_path, node_path=config.node_path)
        self.approvals = approvals or ApprovalAuthority(ttl_s=config.approval_ttl_s)
        self._lock = threading.Lock()
        self._active: dict[str, tuple[str, threading.Event]] = {}   # execution_id -> (fingerprint, cancel)
        self._seen_ids: set[str] = set()
        self._results: "OrderedDict[str, ExecutionResult]" = OrderedDict()

    # ---- availability ---------------------------------------------------------------------
    def runtime_info(self, language: CodeLanguage, refresh: bool = False) -> RuntimeInfo:
        return self.registry.info(language, refresh)

    def runtime_available(self, language: CodeLanguage) -> bool:
        return self.registry.info(language).can_execute

    # ---- entitlements -----------------------------------------------------------------------
    def _entitlement_problem(self) -> RuntimeErrorDetail | None:
        try:
            decision = self._ent.check_tool(CODE_EXEC_TOOL_ID)
            allowed = bool(getattr(decision, "allowed", False))
            message = str(getattr(decision, "message", "") or "code execution is not available on this plan")
        except Exception:                      # fail closed
            allowed, message = False, "entitlement check failed"
        return None if allowed else RuntimeErrorDetail(ErrorCode.ENTITLEMENT_DENIED, message)

    # ---- validation --------------------------------------------------------------------------
    def _static_problems(self, request: ExecutionRequest) -> tuple[list[RuntimeErrorDetail], RuntimeInfo]:
        """Cheap checks that never start a process (except discovery probes cached by the registry)."""
        problems: list[RuntimeErrorDetail] = []
        ent = self._entitlement_problem()
        if ent:
            problems.append(ent)
        if request.intent in NEVER_EXECUTE_INTENTS:
            problems.append(RuntimeErrorDetail(ErrorCode.INTENT_BLOCKED,
                                               f"'{request.intent.value}' requests never execute code"))
        info = self.registry.info(request.language)
        if info.status in (RuntimeStatus.EXECUTION_NOT_SUPPORTED, RuntimeStatus.NOT_EXECUTABLE):
            problems.append(RuntimeErrorDetail(ErrorCode.UNSUPPORTED_LANGUAGE, info.detail))
        elif info.status is RuntimeStatus.NOT_INSTALLED:
            problems.append(RuntimeErrorDetail(ErrorCode.RUNTIME_MISSING, info.detail))
        elif info.status is RuntimeStatus.INVALID:
            problems.append(RuntimeErrorDetail(ErrorCode.RUNTIME_INVALID, info.detail))
        elif not info.can_execute or not info.executable or not Path(info.executable).is_file():
            problems.append(RuntimeErrorDetail(ErrorCode.RUNTIME_INVALID, "runtime executable is not usable"))
        elif request.runtime is not None and request.runtime != info.runtime_id:
            problems.append(RuntimeErrorDetail(ErrorCode.RUNTIME_INVALID,
                                               f"request names runtime '{request.runtime}', language needs '{info.runtime_id}'"))
        if not request.code.strip():
            problems.append(RuntimeErrorDetail(ErrorCode.EMPTY_CODE, "code is empty"))
        elif len(request.code) > MAX_CODE_CHARS or len(request.code.encode("utf-8", "surrogatepass")) > MAX_CODE_BYTES:
            problems.append(RuntimeErrorDetail(ErrorCode.CODE_TOO_LARGE, f"code exceeds {MAX_CODE_CHARS} characters"))
        return problems, info

    def _validate_syntax(self, request: ExecutionRequest, info: RuntimeInfo, base: Path) -> ValidationOutcome:
        backend = self.registry.backend(request.language)
        scratch = None
        try:
            scratch = create_run_dir(base)
            return backend.validate(request.code, info, scratch)
        except WorkspaceError as exc:
            return ValidationOutcome(False, ErrorCode.INVALID_WORKSPACE, str(exc))
        finally:
            if scratch is not None:
                cleanup_run_dir(scratch, base)

    def validate(self, language: CodeLanguage, code: str) -> ValidationOutcome:
        """Public syntax check (no approval needed: it never runs the code)."""
        req = ExecutionRequest(code=code, language=language, message_id="validate", origin=SourceOrigin.USER)
        problems, info = self._static_problems(req)
        blocking = [p for p in problems if p.code not in (ErrorCode.ENTITLEMENT_DENIED, ErrorCode.INTENT_BLOCKED)]
        if blocking:
            return ValidationOutcome(False, blocking[0].code, blocking[0].message)
        try:
            base = validate_base(self.config.workspace_base, self.config.forbidden_roots)
        except WorkspaceError as exc:
            return ValidationOutcome(False, ErrorCode.INVALID_WORKSPACE, str(exc))
        return self._validate_syntax(req, info, base)

    # ---- preparation -----------------------------------------------------------------------
    def prepare(self, request: ExecutionRequest) -> PreparedExecution:
        problems, info = self._static_problems(request)
        validation = ValidationOutcome(False, message="not checked")
        if not any(p.code in {ErrorCode.UNSUPPORTED_LANGUAGE, ErrorCode.RUNTIME_MISSING, ErrorCode.RUNTIME_INVALID,
                              ErrorCode.EMPTY_CODE, ErrorCode.CODE_TOO_LARGE} for p in problems):
            try:
                base = validate_base(request.workspace or self.config.workspace_base, self.config.forbidden_roots)
                validation = self._validate_syntax(request, info, base)
            except WorkspaceError as exc:
                validation = ValidationOutcome(False, ErrorCode.INVALID_WORKSPACE, str(exc))
            if not validation.ok:
                problems.append(RuntimeErrorDetail(validation.code or ErrorCode.INVALID_SYNTAX, validation.message,
                                                   validation.line, validation.column))
        return PreparedExecution(uuid.uuid4().hex, request, info,
                                 validation, not any(p.code is ErrorCode.ENTITLEMENT_DENIED for p in problems),
                                 tuple(problems))

    # ---- execution -------------------------------------------------------------------------
    def _reject(self, execution_id: str, request: ExecutionRequest, code: ErrorCode, message: str,
                info: RuntimeInfo | None = None, line: int | None = None, column: int | None = None) -> ExecutionResult:
        result = ExecutionResult(execution_id, request.request_id, ExecutionStatus.REJECTED, False,
                                 error=RuntimeErrorDetail(code, message, line, column),
                                 runtime_id=info.runtime_id if info else "",
                                 runtime_version=info.version if info else None)
        self._store(result)
        return result

    def _store(self, result: ExecutionResult) -> None:
        with self._lock:
            self._results[result.execution_id] = result
            while len(self._results) > max(1, self.config.result_history):
                self._results.popitem(last=False)

    def execute(self, target: "ExecutionRequest | PreparedExecution", approval: object = None, *,
                execution_id: str | None = None) -> ExecutionResult:
        """Validate, authorize, run, clean up. Never raises for ordinary failures."""
        if isinstance(target, PreparedExecution):
            request, execution_id = target.request, execution_id or target.execution_id
        else:
            request = target
        execution_id = execution_id or uuid.uuid4().hex
        # 0. an execution id is single use (replaying a PreparedExecution is a duplicate)
        with self._lock:
            if execution_id in self._seen_ids or execution_id in self._active:
                dup = True
            else:
                self._seen_ids.add(execution_id)
                dup = False
        if dup:
            return self._reject(execution_id, request, ErrorCode.DUPLICATE, "this execution id was already used")
        try:
            return self._execute(request, approval, execution_id)
        except Exception as exc:                # engine bug must not leak a traceback with code in it
            result = ExecutionResult(execution_id, request.request_id, ExecutionStatus.ERROR, False,
                                     error=RuntimeErrorDetail(ErrorCode.INTERNAL, f"{type(exc).__name__}"))
            self._store(result)
            return result

    def _execute(self, request: ExecutionRequest, approval: object, execution_id: str) -> ExecutionResult:
        # 1. entitlement, intent, language, runtime, size (all independent of anything the caller claims)
        problems, info = self._static_problems(request)
        if problems:
            p = problems[0]
            return self._reject(execution_id, request, p.code, p.message, info)
        # 2. authorization: genuine, bound to THIS request, unexpired, unused. `authorization_state`
        #    on the request is informational and deliberately ignored here.
        try:
            self.approvals.check(request, approval)
        except ApprovalError as exc:
            return self._reject(execution_id, request, exc.code, exc.message, info)
        # 3. workspace base
        try:
            base = validate_base(request.workspace or self.config.workspace_base, self.config.forbidden_roots)
        except WorkspaceError as exc:
            return self._reject(execution_id, request, ErrorCode.INVALID_WORKSPACE, str(exc), info)
        # 4. syntax (still no execution of user code)
        validation = self._validate_syntax(request, info, base)
        if not validation.ok:
            return self._reject(execution_id, request, validation.code or ErrorCode.INVALID_SYNTAX,
                                validation.message, info, validation.line, validation.column)
        # 5. duplicate / concurrency protection, then single-use consumption of the approval
        cancel_event = threading.Event()
        with self._lock:
            if any(fp == request.fingerprint for fp, _ in self._active.values()):
                dup, busy = True, False
            elif len(self._active) >= max(1, self.config.max_concurrent):
                dup, busy = False, True
            else:
                dup = busy = False
                if not self.approvals.consume(approval):          # type: ignore[arg-type]
                    dup = True
                else:
                    self._active[execution_id] = (request.fingerprint, cancel_event)
        if dup:
            return self._reject(execution_id, request, ErrorCode.DUPLICATE,
                                "an identical execution is already running or the approval was used", info)
        if busy:
            return self._reject(execution_id, request, ErrorCode.BUSY, "another execution is already running", info)
        # 6. run in a fresh workspace and always clean up
        run_dir: Path | None = None
        started = time.monotonic()
        outcome = BackendOutcome()
        cleaned: bool | None = None
        try:
            run_dir = create_run_dir(base)
            outcome = self.registry.backend(request.language).execute(request, info, run_dir, cancel_event)
        except WorkspaceError as exc:
            outcome = BackendOutcome(error_code=ErrorCode.INVALID_WORKSPACE, error_message=str(exc))
        finally:
            if run_dir is not None:
                cleaned = cleanup_run_dir(run_dir, base)
            with self._lock:
                self._active.pop(execution_id, None)
        result = self._finalize(execution_id, request, info, outcome, time.monotonic() - started, cleaned)
        self._store(result)
        return result

    def _finalize(self, execution_id: str, request: ExecutionRequest, info: RuntimeInfo, o: BackendOutcome,
                  duration: float, cleaned: bool | None) -> ExecutionResult:
        err = RuntimeErrorDetail(o.error_code, o.error_message, o.error_line) if o.error_code else None
        if o.cancelled:
            status = ExecutionStatus.CANCELLED
        elif o.timed_out:
            status = ExecutionStatus.TIMEOUT
        elif o.error_code in (ErrorCode.SPAWN_FAILED, ErrorCode.ISOLATION_FAILED, ErrorCode.INVALID_WORKSPACE,
                              ErrorCode.INTERNAL):
            status = ExecutionStatus.ERROR
        elif o.error_code is not None:
            status = ExecutionStatus.FAILED
        else:
            status = ExecutionStatus.SUCCESS
        started = status is not ExecutionStatus.ERROR or o.pid is not None
        return ExecutionResult(execution_id, request.request_id, status, status is ExecutionStatus.SUCCESS,
                               o.stdout, o.stderr, o.exit_code, round(duration, 4), o.timed_out, o.cancelled,
                               o.stdout_truncated, o.stderr_truncated, err, info.runtime_id, info.version,
                               cleaned, started)

    def start(self, target: "ExecutionRequest | PreparedExecution", approval: object = None) -> ExecutionHandle:
        """Non-blocking variant: returns a handle whose ``cancel()`` stops the run."""
        execution_id = target.execution_id if isinstance(target, PreparedExecution) else uuid.uuid4().hex
        return ExecutionHandle(self, execution_id, target, approval)

    # ---- cancellation / retrieval ----------------------------------------------------------
    def cancel(self, execution_id: str) -> bool:
        with self._lock:
            entry = self._active.get(execution_id)
        if entry is None:
            return False
        entry[1].set()
        return True

    def is_running(self, execution_id: str) -> bool:
        with self._lock:
            return execution_id in self._active

    def get_result(self, execution_id: str) -> ExecutionResult | None:
        with self._lock:
            return self._results.get(execution_id)

