"""Execution policy for the future execution stage. Stage 6.4A itself NEVER executes.

Rules (tested):
* explanation, review, debugging, generation, ordinary chat and ambiguous content never execute;
* malformed code and prose masquerading as code never execute;
* anything that needs clarification never executes;
* AI-generated code ALWAYS requires confirmation, whatever the settings;
* user-submitted code requires confirmation by default;
* automatic execution is an explicit opt-in (``auto_execute_user_code``), disabled by default, and
  can only ever waive confirmation for USER code - and even then ``executable_now`` stays False here.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import (BlockRole, CodeBlock, DecisionStatus, ExecutionDecision, NEVER_EXECUTE_INTENTS, SourceOrigin,
                     UserIntent, ValidationStatus)


@dataclass(frozen=True)
class ExecutionPolicy:
    #: Future opt-in setting. Default False. Wired to AppSettings in a later stage; not read from disk here.
    auto_execute_user_code: bool = False

    def evaluate(self, *, intent: UserIntent, origin: SourceOrigin, blocks: tuple[CodeBlock, ...],
                 requires_clarification: bool, execution_order_ambiguous: bool,
                 generation_pending: bool = False) -> ExecutionDecision:
        if intent in {UserIntent.ORDINARY_CHAT}:
            return ExecutionDecision(DecisionStatus.NOT_APPLICABLE, False, "nothing to run")
        if intent in NEVER_EXECUTE_INTENTS:
            return ExecutionDecision(DecisionStatus.BLOCKED, False,
                                     "this kind of request never executes code" if intent is not UserIntent.AMBIGUOUS
                                     else "ambiguous content never executes")
        if requires_clarification:
            return ExecutionDecision(DecisionStatus.BLOCKED, False, "clarification is required before anything can run")
        if generation_pending and not blocks:
            return ExecutionDecision(DecisionStatus.NEEDS_CONFIRMATION, True,
                                     "generated code must be shown and confirmed before it can run")
        code = [b for b in blocks if b.role is BlockRole.CODE and not b.inline]
        if not code:
            return ExecutionDecision(DecisionStatus.BLOCKED, False, "no runnable code block")
        if execution_order_ambiguous:
            return ExecutionDecision(DecisionStatus.BLOCKED, False, "execution order is unclear")
        if any(b.validation.status is ValidationStatus.INVALID or b.looks_like_prose for b in code):
            return ExecutionDecision(DecisionStatus.BLOCKED, False, "malformed code never executes")
        if not any(b.runtime_required for b in code):
            return ExecutionDecision(DecisionStatus.BLOCKED, False, "recognised, but there is nothing to execute")
        if origin is SourceOrigin.AI_GENERATED:
            return ExecutionDecision(DecisionStatus.NEEDS_CONFIRMATION, True,
                                     "AI-generated code always requires confirmation")
        if self.auto_execute_user_code:
            return ExecutionDecision(DecisionStatus.CONFIRMATION_WAIVED, False,
                                     "user opted in to automatic execution (not performed in Stage 6.4A)")
        return ExecutionDecision(DecisionStatus.NEEDS_CONFIRMATION, True, "user code requires confirmation by default")
