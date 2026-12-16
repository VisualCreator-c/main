"""Application-generated, request-bound, single-use execution approvals.

Why this is not a boolean: an LLM (or any other untrusted text) can write ``approved=true``
but cannot produce an HMAC under a secret that exists only in this process. The approval is bound
to the request FINGERPRINT (code hash + language + message id + origin + runtime + intent + block),
expires, and is consumed exactly once. Only application code that holds the authority can issue it;
the authority is never exposed to tools or prompts.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import uuid
from typing import Callable

from jarvisai.chat.code_recognition.models import NEVER_EXECUTE_INTENTS

from .models import ErrorCode, ExecutionApproval, ExecutionRequest

DEFAULT_TTL_S = 300.0


class ApprovalError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


class ApprovalAuthority:
    def __init__(self, *, ttl_s: float = DEFAULT_TTL_S, clock: Callable[[], float] = time.time,
                 secret: bytes | None = None) -> None:
        self._secret = secret or secrets.token_bytes(32)
        self._ttl, self._clock = float(ttl_s), clock
        self._lock = threading.Lock()
        self._consumed: set[str] = set()

    def _sign(self, approval_id: str, fingerprint: str, issued: float, expires: float, origin: str) -> str:
        msg = f"{approval_id}|{fingerprint}|{issued!r}|{expires!r}|{origin}".encode("ascii")
        return hmac.new(self._secret, msg, hashlib.sha256).hexdigest()

    def issue(self, request: ExecutionRequest, *, granted_by: str = "user_confirmation") -> ExecutionApproval:
        """Called by the application AFTER the user explicitly confirmed this exact code block."""
        if request.intent in NEVER_EXECUTE_INTENTS:
            raise ApprovalError(ErrorCode.INTENT_BLOCKED,
                                f"intent '{request.intent.value}' never leads to execution")
        if not request.code.strip():
            raise ApprovalError(ErrorCode.EMPTY_CODE, "nothing to approve")
        now = self._clock()
        approval_id = uuid.uuid4().hex
        expires = now + self._ttl
        return ExecutionApproval(approval_id, request.fingerprint, now, expires,
                                 self._sign(approval_id, request.fingerprint, now, expires, request.origin.value),
                                 request.origin, granted_by)

    def check(self, request: ExecutionRequest, approval: object) -> None:
        """Raises ApprovalError unless ``approval`` is genuine, current, unused and bound to ``request``."""
        if not isinstance(approval, ExecutionApproval):
            raise ApprovalError(ErrorCode.NOT_AUTHORIZED, "explicit approval is required")
        expected = self._sign(approval.approval_id, approval.fingerprint, approval.issued_at,
                              approval.expires_at, approval.origin.value)
        if not hmac.compare_digest(expected, str(approval.signature)):
            raise ApprovalError(ErrorCode.NOT_AUTHORIZED, "approval signature is not valid")
        if approval.origin is not request.origin or not hmac.compare_digest(approval.fingerprint, request.fingerprint):
            raise ApprovalError(ErrorCode.NOT_AUTHORIZED,
                                "approval belongs to a different code block, message or origin")
        if self._clock() > approval.expires_at:
            raise ApprovalError(ErrorCode.NOT_AUTHORIZED, "approval has expired")
        with self._lock:
            if approval.approval_id in self._consumed:
                raise ApprovalError(ErrorCode.NOT_AUTHORIZED, "approval was already used")

    def consume(self, approval: ExecutionApproval) -> bool:
        """Atomically mark single use. False if somebody else consumed it first."""
        with self._lock:
            if approval.approval_id in self._consumed:
                return False
            self._consumed.add(approval.approval_id)
            return True
