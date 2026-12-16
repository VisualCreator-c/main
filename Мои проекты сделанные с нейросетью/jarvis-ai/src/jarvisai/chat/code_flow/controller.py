"""Chat <-> code recognition (6.4A) <-> execution engine (6.4B) controller. Stage 6.4C. No Qt.

Authorization model (the whole point of this module):

* The ONLY thing that can approve a run is a short yes/no message the USER typed in the normal chat
  input (``route``), and only while a pending request for that exact code exists. LLM output is only ever
  analysed (``on_generated``); it never reaches ``parse_reply`` and cannot create or resolve a pending request.
* A pending request is in memory only: it is never persisted, so it cannot be revived after a restart.
* The approval object itself comes from the existing ``ApprovalAuthority`` (HMAC, fingerprint-bound,
  single-use, TTL) and is verified again by ``ExecutionEngine``; this module adds no second mechanism.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

from jarvisai.chat.code_recognition.analyzer import CodeAnalyzer
from jarvisai.chat.code_recognition.languages import mentioned_language
from jarvisai.chat.code_recognition.models import (BlockRole, ClarificationReason, CodeAnalysis, CodeBlock, CodeLanguage,
                                                   SourceOrigin, UserIntent)
from jarvisai.execution import (ApprovalError, ErrorCode, ExecutionEngine, ExecutionRequest, ExecutionResult,
                                ExecutionStatus, PreparedExecution, RuntimeStatus)
from jarvisai.i18n.strings import Translator

from .cards import CardState, ExecutionCard, MAX_STORED_CODE, TERMINAL_STATES, clip, redact
from .confirmation import ParsedReply, Reply, parse_reply

log = logging.getLogger(__name__)

MAX_CARDS_PER_MESSAGE = 3
EXPIRED_MEMORY_S = 900.0
CLARIFY_TTL_S = 1800.0                 # unanswered clarification is forgotten after 30 minutes
CLARIFY_MAX_ATTEMPTS = 3               # re-asks before the original task is dropped
CLARIFY_MAX_ANSWER_WORDS = 8           # a longer reply is a new request, not an answer
_LLM_INTENTS = frozenset({UserIntent.ORDINARY_CHAT, UserIntent.EXPLAIN_CODE, UserIntent.REVIEW_CODE,
                          UserIntent.DEBUG_CODE, UserIntent.GENERATE_CODE})


@dataclass
class RouteResult:
    """What the page must do next. All fields are plain data; nothing here executes anything."""
    llm: bool = False                                  # forward the user's message to the local model
    reply: str | None = None                           # assistant text produced by the application
    cards: tuple[ExecutionCard, ...] = ()              # NEW cards (snapshots), shown before ``reply``
    updated: tuple[ExecutionCard, ...] = ()            # existing cards that changed (snapshots)
    generation: CodeAnalysis | None = None             # set with llm=True for "write and run" requests
    kind: str = "ordinary"
    # Stage 6.4D: when a clarification answer ("Python") resumed an earlier task, this is the COMPLETE request
    # (original task + answer). The page sends it to the model instead of the bare answer.
    user_text: str | None = None
    resumed: bool = False


@dataclass
class _Pending:
    card_id: str
    request: ExecutionRequest
    code_sha256: str
    fingerprint: str
    expires_at: float


@dataclass
class _Clarify:
    """The assistant asked a question about a code-writing task and waits for the answer (memory only)."""
    task: str
    asked_at: float
    attempts: int = 1
    question: str = ""


@dataclass
class _Running:
    card_id: str
    handle: object
    generation: int
    cancel_requested: bool = False


class CodeChatController:
    def __init__(self, engine: ExecutionEngine | None, analyzer: CodeAnalyzer | None = None, *, store=None,
                 notify: Callable[[ExecutionCard], None] | None = None, lang: Callable[[], str] = lambda: "ru",
                 clock: Callable[[], float] = time.time, timeout_s: float | None = None) -> None:
        self.engine = engine
        self._timeout_s = timeout_s
        self.analyzer = analyzer or CodeAnalyzer()
        self.store = store
        self._notify = notify
        self._lang = lang
        self._clock = clock
        self._lock = threading.RLock()
        self._pending: "OrderedDict[str, _Pending]" = OrderedDict()
        self._cards: dict[str, ExecutionCard] = {}
        self._running: _Running | None = None
        self._clarify: _Clarify | None = None
        self._expired_recent: list[float] = []
        self._generation = 0
        self._closing = threading.Event()
        self._threads: set[threading.Thread] = set()

    # ------------------------------------------------------------------ helpers
    def _t(self, key: str, **kw: object) -> str:
        text = Translator(self._lang()).t(key)
        return text.format(**kw) if kw else text

    @property
    def ttl_s(self) -> float:
        return float(getattr(getattr(self.engine, "config", None), "approval_ttl_s", 300.0))

    def has_pending(self) -> bool:
        with self._lock:
            return bool(self._pending)

    def is_running(self) -> bool:
        with self._lock:
            return self._running is not None

    def pending_cards(self) -> list[ExecutionCard]:
        with self._lock:
            return [self._cards[p.card_id].snapshot() for p in self._pending.values() if p.card_id in self._cards]

    def _persist(self, card: ExecutionCard) -> None:
        card.updated_at = self._clock()
        if self.store is None:
            return
        try:
            self.store.save_exec_card(card.card_id, card.anchor_id, card.seq, card.state.value, card.to_json())
        except Exception:                                       # history problems must not break the chat
            log.exception("could not persist execution card")

    def _emit(self, card: ExecutionCard) -> None:
        if self._notify is None or self._closing.is_set():
            return
        try:
            self._notify(card.snapshot())
        except Exception:
            log.debug("card notification failed", exc_info=True)

    def _desc(self, card: ExecutionCard) -> str:
        lines = [ln.strip() for ln in card.code.splitlines() if ln.strip()]
        return (lines[0][:40] + ("…" if len(lines[0]) > 40 else "")) if lines else ""

    # ------------------------------------------------------------------ expiry / restart / reset
    def _expire_locked(self) -> list[ExecutionCard]:
        now, out = self._clock(), []
        for card_id, pend in list(self._pending.items()):
            if now > pend.expires_at:
                self._pending.pop(card_id, None)
                card = self._cards.get(card_id)
                if card is not None and card.state is CardState.AWAITING_CONFIRMATION:
                    card.state = CardState.EXPIRED
                    self._persist(card)
                    out.append(card.snapshot())
                    self._expired_recent.append(now)
        self._expired_recent = [t for t in self._expired_recent if now - t <= EXPIRED_MEMORY_S]
        return out

    def sweep(self) -> list[ExecutionCard]:
        """Expire timed-out pending requests. Cheap; the page calls it from a timer."""
        with self._lock:
            return self._expire_locked()

    def recover_after_restart(self) -> int:
        """Rows left 'running' become interrupted, unconfirmed ones expired. Nothing is re-run."""
        if self.store is None:
            return 0
        try:
            return int(self.store.update_exec_card_states({
                CardState.RUNNING.value: CardState.INTERRUPTED.value,
                CardState.AWAITING_CONFIRMATION.value: CardState.EXPIRED.value,
                CardState.DETECTED.value: CardState.EXPIRED.value}))
        except Exception:
            log.exception("could not recover execution cards")
            return 0

    def reset(self) -> list[ExecutionCard]:
        """History was cleared: drop pending requests and stop the current run."""
        with self._lock:
            self._generation += 1
            self._clarify = None
            out = []
            for card_id in list(self._pending):
                card = self._cards.get(card_id)
                self._pending.pop(card_id, None)
                if card is not None:
                    card.state, card.cancel_reason = CardState.CANCELLED, "declined"
                    out.append(card.snapshot())
            running = self._running
            self._cards.clear()
        if running is not None:
            try:
                running.handle.cancel()
            except Exception:
                log.debug("cancel during reset failed", exc_info=True)
        return out

    def shutdown(self, timeout: float = 4.0) -> None:
        """Application is closing: stop the run, never call back into the UI afterwards."""
        self._closing.set()
        with self._lock:
            running = self._running
            self._pending.clear()
        if running is not None:
            running.cancel_requested = True
            try:
                running.handle.cancel()
                running.handle.wait(timeout)
            except Exception:
                log.debug("cancel during shutdown failed", exc_info=True)
        for thread in list(self._threads):
            thread.join(timeout=1.0)

    # ------------------------------------------------------------------ card construction
    def _new_card(self, block: CodeBlock, *, origin: SourceOrigin, message_id: str, anchor_id: int | None,
                  seq: int) -> ExecutionCard:
        code, _ = clip(block.source, MAX_STORED_CODE)
        card = ExecutionCard(anchor_id=anchor_id, seq=seq, message_id=message_id, origin=origin.value,
                             language=block.language.value, language_label=block.language_label,
                             runtime_id=block.runtime_name or "", code=block.source if len(block.source) <= MAX_STORED_CODE
                             else code)
        card.state = CardState.DETECTED
        return card

    def _classify_problems(self, card: ExecutionCard, prepared: PreparedExecution) -> None:
        card.runtime_id = prepared.runtime.runtime_id or card.runtime_id
        card.runtime_status = prepared.runtime.status.value
        card.runtime_version = prepared.runtime.version or ""
        checked = prepared.validation.message != "not checked" or prepared.validation.ok
        card.validation_ok = prepared.validation.ok if checked else None
        card.validation_message = prepared.validation.message if checked and not prepared.validation.ok else ""
        card.validation_line = prepared.validation.line
        codes = {p.code: p for p in prepared.problems}
        if not prepared.problems:
            card.state = CardState.AWAITING_CONFIRMATION
            return
        for p in prepared.problems:
            log.info("execution blocked before start: %s (%s)", p.code.value, p.message[:200])
        order = [(ErrorCode.ENTITLEMENT_DENIED, CardState.DENIED),
                 (ErrorCode.UNSUPPORTED_LANGUAGE, CardState.RUNTIME_UNAVAILABLE),
                 (ErrorCode.RUNTIME_MISSING, CardState.RUNTIME_UNAVAILABLE),
                 (ErrorCode.RUNTIME_INVALID, CardState.RUNTIME_UNAVAILABLE),
                 (ErrorCode.INVALID_SYNTAX, CardState.VALIDATION_FAILED),
                 (ErrorCode.RESTRICTED_FEATURE, CardState.VALIDATION_FAILED),
                 (ErrorCode.EMPTY_CODE, CardState.VALIDATION_FAILED),
                 (ErrorCode.CODE_TOO_LARGE, CardState.VALIDATION_FAILED)]
        for code, state in order:
            if code in codes:
                card.state, card.error_code = state, code.value
                if state is CardState.VALIDATION_FAILED:
                    card.validation_ok = False
                    card.validation_message = redact(codes[code].message)[:300]
                    card.validation_line = codes[code].line
                return
        first = prepared.problems[0]
        card.state, card.error_code = CardState.REJECTED, first.code.value

    def _validation_phrase(self, card: ExecutionCard) -> str:
        if card.validation_ok:
            return self._t("flow.validation.ok")
        return self._t("flow.validation.failed", detail="")

    def _problem_reply(self, card: ExecutionCard) -> str:
        from .view import language_label
        name = language_label(card)
        detail = ""
        if card.validation_message:
            detail = f" ({self._t('card.line', n=card.validation_line) + ': ' if card.validation_line else ''}" \
                     f"{card.validation_message[:140]})"
        code = card.error_code
        if code == ErrorCode.ENTITLEMENT_DENIED.value:
            return self._t("flow.r.denied")
        if code == ErrorCode.UNSUPPORTED_LANGUAGE.value:
            return self._t("flow.r.unsupported", lang=name)
        if code == ErrorCode.RUNTIME_MISSING.value:
            key = "flow.r.runtime_missing_javascript" if card.language == "javascript" else "flow.r.runtime_missing_python"
            return self._t(key)
        if code == ErrorCode.RUNTIME_INVALID.value:
            return self._t("flow.r.runtime_invalid", lang=name)
        if code in (ErrorCode.INVALID_SYNTAX.value, ErrorCode.RESTRICTED_FEATURE.value, ErrorCode.EMPTY_CODE.value):
            return self._t("flow.r.invalid", detail=detail)
        if code == ErrorCode.CODE_TOO_LARGE.value:
            return self._t("flow.r.too_large")
        return self._t("flow.r.not_started")

    # ------------------------------------------------------------------ code blocks -> cards
    def _cards_for_blocks(self, analysis: CodeAnalysis, *, origin: SourceOrigin, anchor_id: int | None) -> RouteResult:
        """Create cards for the runnable blocks of ``analysis`` and register pending requests. Never executes."""
        message_id = f"chat-{uuid.uuid4().hex[:12]}"
        code_blocks = [b for b in analysis.blocks if b.role is BlockRole.CODE and not b.inline]
        # --- clarification first: the analyzer says the code must not be run yet
        if analysis.requires_clarification or analysis.intent is UserIntent.AMBIGUOUS:
            cards = []
            invalid = ClarificationReason.INVALID_CODE in analysis.clarification_reasons
            for seq, block in enumerate(code_blocks[:MAX_CARDS_PER_MESSAGE]):
                card = self._new_card(block, origin=origin, message_id=message_id, anchor_id=anchor_id, seq=seq)
                if invalid and block.validation.status.value == "invalid":
                    card.state, card.validation_ok = CardState.VALIDATION_FAILED, False
                    card.validation_message = redact(block.validation.message)[:300]
                    card.validation_line = block.validation.line
                else:
                    card.state = CardState.WAITING_CLARIFICATION
                self._register(card)
                cards.append(card.snapshot())
            return RouteResult(reply=analysis.clarification_question or self._t("flow.r.not_started"),
                               cards=tuple(cards), kind="clarify")
        runnable = [b for b in code_blocks if b.is_executable_candidate][:MAX_CARDS_PER_MESSAGE]
        if not runnable:
            return RouteResult(llm=origin is SourceOrigin.USER, kind="no_runnable")
        if self.engine is None:
            cards = []
            for seq, block in enumerate(runnable):
                card = self._new_card(block, origin=origin, message_id=message_id, anchor_id=anchor_id, seq=seq)
                card.state, card.error_code = CardState.REJECTED, "internal_error"
                card.error_note = "engine unavailable"
                self._register(card)
                cards.append(card.snapshot())
            return RouteResult(reply=self._t("flow.r.engine_off"), cards=tuple(cards), kind="engine_off")
        cards: list[ExecutionCard] = []
        requests: dict[str, ExecutionRequest] = {}
        for seq, block in enumerate(runnable):
            card = self._new_card(block, origin=origin, message_id=message_id, anchor_id=anchor_id, seq=seq)
            try:
                extra = {"timeout_s": self._timeout_s} if self._timeout_s else {}
                request = ExecutionRequest.from_code_block(block, message_id=message_id, origin=origin,
                                                           intent=analysis.intent, **extra)
                prepared = self.engine.prepare(request)          # blocking: runs on a worker thread
                card.request_id = request.request_id
                card.code_sha256 = request.code_sha256
                self._classify_problems(card, prepared)
                requests[card.card_id] = request
            except Exception:
                log.exception("could not prepare code block for execution")
                card.state, card.error_code = CardState.REJECTED, ErrorCode.INTERNAL.value
            cards.append(card)
        awaiting = [c for c in cards if c.state is CardState.AWAITING_CONFIRMATION]
        with self._lock:
            for card in cards:
                self._cards[card.card_id] = card
                if card.state is CardState.AWAITING_CONFIRMATION:
                    request = requests[card.card_id]
                    card.expires_at = self._clock() + self.ttl_s
                    self._pending[card.card_id] = _Pending(card.card_id, request, request.code_sha256,
                                                           request.fingerprint, card.expires_at)
                self._persist(card)
            self._expired_recent.clear() if awaiting else None
        snaps = tuple(c.snapshot() for c in cards)
        if len(awaiting) == 1:
            card = awaiting[0]
            from .view import language_label
            key = "flow.q.confirm_ai" if origin is SourceOrigin.AI_GENERATED else "flow.q.confirm_user"
            reply = self._t(key, lang=language_label(card), validation=self._validation_phrase(card))
            return RouteResult(reply=reply, cards=snaps, kind="confirm_question")
        if len(awaiting) > 1:
            return RouteResult(reply=self._which_question(), cards=snaps, kind="which_question")
        # nothing can be run: explain the first problem; plain pasted code is still passed to the model
        reply = self._problem_reply(cards[0]) if cards else None
        return RouteResult(llm=origin is SourceOrigin.USER and analysis.intent is UserIntent.CODE_SUBMITTED,
                           reply=reply, cards=snaps, kind="blocked")

    def _register(self, card: ExecutionCard) -> None:
        with self._lock:
            self._cards[card.card_id] = card
            self._persist(card)

    def _which_question(self) -> str:
        from .view import language_label
        with self._lock:
            items = [self._t("flow.q.which_item", n=i, lang=language_label(self._cards[p.card_id]),
                             preview=self._desc(self._cards[p.card_id]))
                     for i, p in enumerate(self._pending.values(), start=1) if p.card_id in self._cards]
        return self._t("flow.q.which", items="\n".join(items))

    # ------------------------------------------------------------------ public routing
    def route(self, text: str, *, anchor_id: int | None = None) -> RouteResult:
        """Decide what to do with ONE message typed by the user. Blocking: call from a worker thread."""
        text = text if isinstance(text, str) else str(text or "")
        with self._lock:
            expired = self._expire_locked()
        parsed = parse_reply(text)
        if parsed is not None:
            result = self._handle_reply(parsed)
            if result is not None:
                result.updated = tuple(result.updated) + tuple(expired)
                return result
        with self._lock:
            running = self._running is not None
        if running:
            return RouteResult(reply=self._t("flow.r.while_running"), kind="busy", updated=tuple(expired))
        resumed = self._continue_clarification(text, parsed, anchor_id)
        if resumed is not None:
            resumed.updated = tuple(resumed.updated) + tuple(expired)
            return resumed
        try:
            analysis = self.analyzer.analyze(text)
        except Exception:
            log.exception("code analysis failed; treating the message as ordinary chat")
            return RouteResult(llm=True, kind="analysis_error", updated=tuple(expired))
        result = self._route_analysis(analysis, anchor_id)
        result.updated = tuple(result.updated) + tuple(expired)
        if result.kind == "clarify" and not result.llm and not result.cards and not analysis.code_detected \
                and ClarificationReason.LANGUAGE_UNKNOWN in analysis.clarification_reasons \
                and analysis.intent is UserIntent.GENERATE_AND_EXECUTE:
            # The task is kept so the user's answer ("Python") resumes it instead of starting a new chat turn.
            question = self._t("flow.q.language_for_task")
            result.reply = question
            with self._lock:
                self._clarify = _Clarify(task=text, asked_at=self._clock(), question=question)
        return result

    # ------------------------------------------------------------------ clarification continuation (6.4D)
    def has_clarification(self) -> bool:
        with self._lock:
            return self._clarify is not None

    def _compose_task(self, task: str, answer: str) -> str:
        """Original request + the user's answer as ONE self-contained instruction (no per-example wording)."""
        answer = answer.strip().rstrip(".!?…")
        cyr = sum("а" <= ch.lower() <= "я" or ch.lower() == "ё" for ch in task)
        suffix = f"На языке {answer}." if cyr >= max(1, sum(ch.isalpha() for ch in task) // 3) else f"Use {answer}."
        return f"{task.strip()}\n\n{suffix}"

    def _continue_clarification(self, text: str, parsed: ParsedReply | None, anchor_id: int | None) -> RouteResult | None:
        with self._lock:
            clar = self._clarify
            if clar is None:
                return None
            if self._clock() - clar.asked_at > CLARIFY_TTL_S:
                self._clarify = None
                return None
        if parsed is not None and parsed.kind in (Reply.NO, Reply.CANCEL):
            with self._lock:
                self._clarify = None
            return RouteResult(reply=self._t("flow.r.clarify_cancelled"), kind="clarify_cancelled")
        words = len(text.split())
        language = mentioned_language(text) if words <= CLARIFY_MAX_ANSWER_WORDS else None
        if language is not None:
            combined = self._compose_task(clar.task, text)
            try:
                analysis = self.analyzer.analyze(combined)
            except Exception:
                log.exception("analysis of the resumed task failed; sending it to the model as ordinary chat")
                with self._lock:
                    self._clarify = None
                return RouteResult(llm=True, kind="analysis_error", user_text=combined, resumed=True)
            with self._lock:
                self._clarify = None
            result = self._route_analysis(analysis, anchor_id)
            result.user_text, result.resumed = combined, True
            return result
        if words > CLARIFY_MAX_ANSWER_WORDS:                  # a new, unrelated request: forget the old task
            with self._lock:
                self._clarify = None
            return None
        with self._lock:                                      # short answer that names no language: ask again
            clar.attempts += 1
            if clar.attempts > CLARIFY_MAX_ATTEMPTS:
                self._clarify = None
                return None
            return RouteResult(reply=clar.question, kind="clarify")

    def _route_analysis(self, analysis: CodeAnalysis, anchor_id: int | None) -> RouteResult:
        intent = analysis.intent
        if intent in _LLM_INTENTS:
            return RouteResult(llm=True, kind=intent.value)
        if intent is UserIntent.GENERATE_AND_EXECUTE:
            if analysis.requires_clarification and analysis.clarification_question:
                return RouteResult(reply=analysis.clarification_question, kind="clarify")
            return RouteResult(llm=True, generation=analysis, kind="generate_and_execute")
        if intent is UserIntent.AMBIGUOUS:
            if analysis.clarification_question:
                result = self._cards_for_blocks(analysis, origin=SourceOrigin.USER, anchor_id=anchor_id) \
                    if analysis.code_detected else RouteResult()
                result.llm, result.kind = False, "clarify"
                result.reply = analysis.clarification_question
                return result
            return RouteResult(llm=True, kind="ambiguous")
        # CODE_SUBMITTED / EXECUTE_CODE
        if not analysis.code_detected:
            if analysis.clarification_question:
                return RouteResult(reply=analysis.clarification_question, kind="clarify")
            return RouteResult(llm=True, kind="no_code")
        result = self._cards_for_blocks(analysis, origin=SourceOrigin.USER, anchor_id=anchor_id)
        if result.kind == "no_runnable" and intent is UserIntent.EXECUTE_CODE:
            result.llm = False
            result.reply = analysis.clarification_question or self._t("flow.r.not_started")
        return result

    def on_generated(self, response_text: str, request: CodeAnalysis | None, *, anchor_id: int | None = None
                     ) -> RouteResult:
        """The model answered a "write and run" request. The code is analysed as AI-generated (always needs
        confirmation) and shown; nothing runs until the user confirms in chat. Blocking: worker thread."""
        try:
            gen = self.analyzer.analyze_generated_output(response_text, request=request)
        except Exception:
            log.exception("analysis of generated code failed")
            return RouteResult(reply=self._t("flow.r.error"), kind="analysis_error")
        if not any(b.is_executable_candidate for b in gen.blocks):
            return RouteResult(reply=self._t("flow.r.gen_none"), kind="gen_none")
        return self._cards_for_blocks(gen, origin=SourceOrigin.AI_GENERATED, anchor_id=anchor_id)

    # ------------------------------------------------------------------ yes / no / cancel
    def _select(self, parsed: ParsedReply) -> tuple[list[_Pending], str | None]:
        """Pick the pending request(s) the reply refers to; (targets, reason-if-ambiguous)."""
        pend = list(self._pending.values())
        if parsed.all_requests:
            return pend, None
        if parsed.index is not None:
            if parsed.index <= len(pend):
                chosen = pend[parsed.index - 1]
                if parsed.language and self._cards[chosen.card_id].language != parsed.language:
                    return [], "unknown"
                return [chosen], None
            return [], "unknown"
        if parsed.language:
            match = [p for p in pend if self._cards[p.card_id].language == parsed.language]
            if len(match) == 1:
                return match, None
            return [], "unknown" if not match else "ambiguous"
        if len(pend) == 1:
            return pend, None
        return [], "ambiguous"

    def _handle_reply(self, parsed: ParsedReply) -> RouteResult | None:
        with self._lock:
            running = self._running
            if parsed.kind is Reply.CANCEL and running is not None:
                running.cancel_requested = True
                try:
                    running.handle.cancel()
                except Exception:
                    log.exception("cancel failed")
                return RouteResult(reply=self._t("flow.r.cancelling"), kind="cancelling")
            if not self._pending:
                if parsed.kind is Reply.YES and self._expired_recent:
                    self._expired_recent.clear()
                    return RouteResult(reply=self._t("flow.r.expired"), kind="expired")
                return None                      # nothing pending: an ordinary message ("да" is just chat)
            targets, problem = self._select(parsed)
            if problem == "unknown":
                return RouteResult(reply=self._t("flow.r.unknown_choice"), kind="unknown_choice")
            if problem == "ambiguous":
                return RouteResult(reply=self._which_question(), kind="which_question")
            if parsed.kind is Reply.YES:
                if running is not None:
                    return RouteResult(reply=self._t("flow.r.busy_running"), kind="busy")
                return self._confirm_locked(targets[0])
            updated = []
            for pend in targets:                 # NO / CANCEL with nothing running
                self._pending.pop(pend.card_id, None)
                card = self._cards[pend.card_id]
                card.state, card.cancel_reason = CardState.CANCELLED, "declined"
                self._persist(card)
                updated.append(card.snapshot())
            key = "flow.r.declined_all" if len(targets) > 1 else "flow.r.declined"
            return RouteResult(reply=self._t(key), updated=tuple(updated), kind="declined")

    def _confirm_locked(self, pend: _Pending) -> RouteResult:
        card = self._cards[pend.card_id]
        self._pending.pop(pend.card_id, None)
        request = pend.request
        if self._clock() > pend.expires_at:
            card.state = CardState.EXPIRED
            self._persist(card)
            return RouteResult(reply=self._t("flow.r.expired"), updated=(card.snapshot(),), kind="expired")
        if (request.code_sha256 != pend.code_sha256 or request.fingerprint != pend.fingerprint
                or request.message_id != card.message_id):
            log.warning("pending request no longer matches its recorded fingerprint; refusing")
            card.state, card.error_code = CardState.REJECTED, ErrorCode.NOT_AUTHORIZED.value
            self._persist(card)
            return RouteResult(reply=self._t("flow.r.not_started"), updated=(card.snapshot(),), kind="rejected")
        assert self.engine is not None
        try:
            approval = self.engine.approvals.issue(request)       # existing 6.4B mechanism, after user confirmation
            handle = self.engine.start(request, approval)
        except ApprovalError as exc:
            log.info("approval refused: %s", exc.code.value)
            card.state, card.error_code = CardState.REJECTED, exc.code.value
            self._persist(card)
            return RouteResult(reply=self._t("flow.r.not_started"), updated=(card.snapshot(),), kind="rejected")
        except Exception:
            log.exception("could not start execution")
            card.state, card.error_code = CardState.REJECTED, ErrorCode.INTERNAL.value
            self._persist(card)
            return RouteResult(reply=self._t("flow.r.error"), updated=(card.snapshot(),), kind="rejected")
        card.state, card.execution_id, card.expires_at = CardState.RUNNING, getattr(handle, "execution_id", ""), None
        self._persist(card)
        run = _Running(card.card_id, handle, self._generation)
        self._running = run
        thread = threading.Thread(target=self._watch, args=(run,), name="jarvis-exec-watch", daemon=True)
        self._threads.add(thread)
        thread.start()
        return RouteResult(updated=(card.snapshot(),), kind="started")

    # ------------------------------------------------------------------ completion
    def _watch(self, run: _Running) -> None:
        handle = run.handle
        try:
            while not handle.wait(0.2):
                pass
            result = handle.result
        except Exception:
            log.exception("execution watcher failed")
            result = None
        try:
            self._finish(run, result)
        finally:
            self._threads.discard(threading.current_thread())

    def _finish(self, run: _Running, result: ExecutionResult | None) -> None:
        with self._lock:
            if self._running is run:
                self._running = None
            card = self._cards.get(run.card_id)
            stale = run.generation != self._generation
            if card is None or stale:
                return
            if result is None:
                card.state, card.error_code = CardState.FAILED, ErrorCode.INTERNAL.value
            else:
                self._apply_result(card, result, run)
            if self._closing.is_set() and card.state is CardState.CANCELLED:
                card.state, card.cancel_reason = CardState.INTERRUPTED, "shutdown"
            self._persist(card)
        self._emit(card)

    def _apply_result(self, card: ExecutionCard, r: ExecutionResult, run: _Running) -> None:
        card.stdout, card.stderr = redact(r.stdout), redact(r.stderr)
        card.stdout_truncated, card.stderr_truncated = r.stdout_truncated, r.stderr_truncated
        card.exit_code, card.duration_s = r.exit_code, r.duration_s
        card.timed_out, card.cancelled = r.timed_out, r.cancelled
        card.runtime_version = r.runtime_version or card.runtime_version
        card.error_code = r.error.code.value if r.error else ""
        if r.error:
            log.info("execution finished: status=%s code=%s detail=%s", r.status.value, r.error.code.value,
                     r.error.message[:200])
        status = r.status
        if status is ExecutionStatus.SUCCESS and r.success:
            card.state = CardState.SUCCESS
        elif status is ExecutionStatus.TIMEOUT:
            card.state = CardState.TIMEOUT
        elif status is ExecutionStatus.CANCELLED:
            card.state, card.cancel_reason = CardState.CANCELLED, "user"
        elif status is ExecutionStatus.REJECTED:
            code = r.error.code if r.error else ErrorCode.INTERNAL
            if code is ErrorCode.ENTITLEMENT_DENIED:
                card.state = CardState.DENIED
            elif code in (ErrorCode.UNSUPPORTED_LANGUAGE, ErrorCode.RUNTIME_MISSING, ErrorCode.RUNTIME_INVALID):
                card.state = CardState.RUNTIME_UNAVAILABLE
            elif code in (ErrorCode.INVALID_SYNTAX, ErrorCode.RESTRICTED_FEATURE, ErrorCode.EMPTY_CODE,
                          ErrorCode.CODE_TOO_LARGE):
                card.state, card.validation_ok = CardState.VALIDATION_FAILED, False
                card.validation_message = redact(r.error.message)[:300] if r.error else ""
                card.validation_line = r.error.line if r.error else None
            else:
                card.state = CardState.REJECTED
        else:                                                   # FAILED / ERROR / anything unexpected
            card.state = CardState.FAILED
