"""CodeAnalyzer: the orchestrator for Stage 6.4A.

Pipeline: size guard -> exact extraction -> per-block language detection -> deterministic intent
rules -> optional local-LLM assistance (validated, advisory) -> syntax validation -> dependency /
order analysis -> clarification -> execution policy -> ``CodeAnalysis``.

Nothing here runs, compiles-and-runs, imports or evaluates user code. ``analyze`` never raises for
any ``str`` input.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Sequence

from . import messages as msg
from .dependencies import find_dependencies, resolve_execution_order
from .detectors import detect_language
from .extraction import RawBlock, extract, line_ending_of
from .intent import IntentDecision, classify_intent
from .languages import DISPLAY_NAMES, mentioned_language, runtime_for
from .llm_assist import (IntentLLM, LLM_LANGUAGE_CONFIDENCE_CAP, LlmResponseError, LlmVerdict, MIN_ACCEPTED_CONFIDENCE,
                         build_prompt, consistent_with_context, parse_llm_response)
from .models import (BlockRole, ClarificationReason as R, CodeAnalysis, CodeBlock, CodeLanguage as L, DecisionStatus,
                     DetectionMethod, ExecutionDecision, ExecutionIntent, GenerationRequest, NEVER_EXECUTE_INTENTS,
                     SourceOrigin, UserIntent, ValidationResult, ValidationStatus)
from .policy import ExecutionPolicy
from .validation import ValidatorRegistry, default_registry

_OUTPUT_START = re.compile(r"\A\s*(?:Traceback \(most recent call last\):|(?:[A-Z]\w*)?(?:Error|Exception)\b[^\n]*:)")
_CYR = re.compile(r"[\u0400-\u04FF]")
_LAT = re.compile(r"[A-Za-z]")
_STATUS_RANK = {ValidationStatus.INVALID: 0, ValidationStatus.NOT_CHECKED: 1, ValidationStatus.PLAUSIBLE: 2,
                ValidationStatus.VALID: 3}


@dataclass(frozen=True)
class AnalyzerConfig:
    """Tunable thresholds. Defaults are conservative."""
    confident_language: float = 0.65   # below this a language is reported with a confirmation question
    max_message_chars: int = 500_000   # larger messages are refused (clarification), never scanned
    llm_language_min_confidence: float = 0.7
    policy: ExecutionPolicy = field(default_factory=ExecutionPolicy)


def detect_message_language(text: str) -> str:
    cyr, lat = len(_CYR.findall(text)), len(_LAT.findall(text))
    if cyr + lat == 0:
        return "en"
    if cyr >= max(3, 0.3 * (cyr + lat)) or (cyr and cyr >= lat):
        return "ru"
    return "en" if lat else "other"


class CodeAnalyzer:
    """Reusable, UI-independent analyzer. Construct once; ``analyze`` is thread-safe (no shared state)."""

    def __init__(self, *, config: AnalyzerConfig | None = None, validators: ValidatorRegistry | None = None,
                 llm: IntentLLM | None = None) -> None:
        self.config = config or AnalyzerConfig()
        self.validators = validators or default_registry()
        self.llm = llm

    # ------------------------------------------------------------------ public API
    def analyze(self, message: str, *, origin: SourceOrigin = SourceOrigin.USER, filename: str | None = None,
                llm: IntentLLM | None = None) -> CodeAnalysis:
        """Analyse a chat message (user prose with optional code)."""
        text = message if isinstance(message, str) else str(message or "")
        lang = detect_message_language(text)
        if len(text) > self.config.max_message_chars:
            return self._refused_too_large(lang, origin)
        extraction = extract(text)
        blocks = self._build_blocks(extraction.blocks, filename)
        has_code = any(b.role is BlockRole.CODE for b in blocks)
        decision = classify_intent(extraction.prose, has_code=has_code)
        mention = mentioned_language(extraction.prose)

        llm_status = "not_used"
        engine = llm or self.llm
        if engine is not None and self._should_consult_llm(decision, blocks):
            decision, blocks, llm_status = self._consult_llm(engine, extraction.prose, blocks, decision, has_code)
        blocks = self._finalise_blocks(blocks)
        return self._assemble(text, lang, blocks, decision, mention, origin, llm_status, request=None)

    def analyze_generated_output(self, response_text: str, *, request: CodeAnalysis | None = None) -> CodeAnalysis:
        """Analyse code produced by the AI itself. Origin is AI_GENERATED: confirmation is ALWAYS required.

        ``request`` is the earlier analysis of the user's message; a ``generate_and_execute`` request is
        carried over so a later stage knows the user also asked to run the result."""
        text = response_text if isinstance(response_text, str) else str(response_text or "")
        lang = request.message_language if request else detect_message_language(text)
        if len(text) > self.config.max_message_chars:
            return self._refused_too_large(lang, SourceOrigin.AI_GENERATED)
        extraction = extract(text)
        blocks = self._finalise_blocks(self._build_blocks(extraction.blocks, None))
        wants_run = request is not None and request.intent is UserIntent.GENERATE_AND_EXECUTE
        intent = UserIntent.GENERATE_AND_EXECUTE if wants_run else UserIntent.GENERATE_CODE
        decision = IntentDecision(intent, 0.9, execution_requested=wants_run,
                                  generation_task=None, target_language=request.generation.target_language
                                  if request and request.generation else None)
        return self._assemble(text, lang, blocks, decision, None, SourceOrigin.AI_GENERATED, "not_used",
                              request=request)

    # ------------------------------------------------------------------ blocks
    def _build_blocks(self, raws: Sequence[RawBlock], filename: str | None) -> tuple[CodeBlock, ...]:
        out: list[CodeBlock] = []
        single = len(raws) == 1
        for index, raw in enumerate(raws):
            hint = raw.filename or (filename if single and filename else "")
            det = detect_language(raw.source, fence_label=raw.fence_label, filename=hint)
            is_output = any(e.startswith("output_label:") for e in det.evidence) or (
                raw.fenced and not raw.fence_label and not hint and bool(_OUTPUT_START.match(raw.source)))
            role = BlockRole.CODE
            if is_output:
                role = BlockRole.OUTPUT
            elif det.looks_like_prose and not raw.inline:
                role = BlockRole.PROSE
            elif raw.fenced and det.language is L.UNKNOWN and det.looks_like_prose:
                role = BlockRole.PROSE
            language = det.language
            runtime = runtime_for(language) if role is BlockRole.CODE else None
            out.append(CodeBlock(
                index=index, source=raw.source, raw=raw.raw, start=raw.start, end=raw.end, language=language,
                language_confidence=det.confidence if role is not BlockRole.OUTPUT else 0.0,
                detection_method=det.method, role=role, fenced=raw.fenced, terminated=raw.terminated,
                fence_label=raw.fence_label, filename=hint, language_label=det.language_label,
                line_ending=line_ending_of(raw.source), evidence=det.evidence, looks_like_prose=det.looks_like_prose
                and role is not BlockRole.OUTPUT, inline=raw.inline, runtime_required=runtime is not None,
                runtime_name=runtime))
        return tuple(out)

    def _finalise_blocks(self, blocks: tuple[CodeBlock, ...]) -> tuple[CodeBlock, ...]:
        validated: list[CodeBlock] = []
        for b in blocks:
            if b.role is BlockRole.OUTPUT or b.language in (L.UNKNOWN, L.OTHER):
                result = ValidationResult(ValidationStatus.NOT_CHECKED, "not source code in a checkable language"
                                          if b.role is BlockRole.OUTPUT else "language not checkable")
            elif not b.terminated:
                result = ValidationResult(ValidationStatus.INVALID, "the code fence was never closed")
            else:
                result = self.validators.validate(b.language, b.source)
            validated.append(replace(b, validation=result))
        deps = find_dependencies(validated)
        return tuple(replace(b, dependencies=deps.get(b.index, ())) for b in validated)

    # ------------------------------------------------------------------ LLM assistance
    def _should_consult_llm(self, decision: IntentDecision, blocks: Sequence[CodeBlock]) -> bool:
        if decision.intent is UserIntent.AMBIGUOUS or decision.confidence < MIN_ACCEPTED_CONFIDENCE:
            return True
        code = [b for b in blocks if b.role is BlockRole.CODE]
        return bool(code) and all(b.language is L.UNKNOWN for b in code)

    def _consult_llm(self, engine: IntentLLM, prose: str, blocks: tuple[CodeBlock, ...], decision: IntentDecision,
                     has_code: bool) -> tuple[IntentDecision, tuple[CodeBlock, ...], str]:
        system, user = build_prompt(prose, [b for b in blocks if b.role is not BlockRole.OUTPUT])
        try:
            raw = engine.complete(system, user)
        except Exception:  # noqa: BLE001 - no model / timeout / any engine failure: deterministic result stands
            return decision, blocks, "unavailable"
        try:
            verdict = parse_llm_response(raw)
        except LlmResponseError:
            return decision, blocks, "rejected"
        if verdict.confidence < MIN_ACCEPTED_CONFIDENCE or not consistent_with_context(verdict, has_code=has_code):
            return decision, blocks, "rejected"
        # Intent: the model may only resolve an ambiguity, never override a firm deterministic result.
        if decision.intent is UserIntent.AMBIGUOUS and verdict.intent is not UserIntent.AMBIGUOUS:
            decision = replace(decision, intent=verdict.intent, confidence=min(0.75, verdict.confidence),
                               secondary=(), execution_requested=False,
                               cues=decision.cues + ("llm_intent",))
        # Language: only fills in "unknown", capped below the confident threshold (so it is confirmed with the user).
        if verdict.language is not L.UNKNOWN and verdict.confidence >= self.config.llm_language_min_confidence:
            changed: list[CodeBlock] = []
            for b in blocks:
                if b.role is BlockRole.CODE and b.language is L.UNKNOWN and not b.looks_like_prose:
                    rt = runtime_for(verdict.language)
                    b = replace(b, language=verdict.language, detection_method=DetectionMethod.LLM,
                                language_confidence=min(verdict.confidence, LLM_LANGUAGE_CONFIDENCE_CAP),
                                evidence=b.evidence + ("llm_language",), runtime_required=rt is not None,
                                runtime_name=rt)
                changed.append(b)
            blocks = tuple(changed)
        return decision, blocks, "accepted"

    # ------------------------------------------------------------------ assembly
    def _assemble(self, text: str, lang: str, blocks: tuple[CodeBlock, ...], decision: IntentDecision,
                  mention: L | None, origin: SourceOrigin, llm_status: str,
                  request: CodeAnalysis | None) -> CodeAnalysis:
        cfg = self.config
        intent = decision.intent
        code_blocks = [b for b in blocks if b.role is BlockRole.CODE]
        prose_blocks = [b for b in blocks if b.role is BlockRole.PROSE]
        code_detected = bool(code_blocks)
        # A fence that only wraps ordinary text is a submitted-but-not-code artefact.
        if not code_detected and prose_blocks and intent in {UserIntent.ORDINARY_CHAT, UserIntent.CODE_SUBMITTED}:
            intent = UserIntent.AMBIGUOUS

        primary = None
        pool = [b for b in code_blocks if not b.inline] or code_blocks
        if pool:
            primary = max(pool, key=lambda b: (b.language is not L.UNKNOWN, b.language_confidence, -b.index))
        elif prose_blocks:
            primary = prose_blocks[0]
        language = primary.language if primary else L.UNKNOWN
        language_conf = primary.language_confidence if (primary and primary.role is BlockRole.CODE) else 0.0
        if primary is not None and primary.role is BlockRole.PROSE:
            language_conf = 0.0 if primary.language is L.UNKNOWN else min(primary.language_confidence, 0.3)

        # Execution-order analysis over runnable blocks.
        runnable = [b.index for b in code_blocks if b.is_executable_candidate]
        deps = {b.index: b.dependencies for b in blocks}
        order, order_ambiguous = resolve_execution_order(runnable, deps)
        if len(runnable) <= 1:
            order_ambiguous = False

        generation: GenerationRequest | None = None
        if intent is UserIntent.GENERATE_AND_EXECUTE or (intent is UserIntent.GENERATE_CODE and origin is SourceOrigin.USER):
            if request is not None and request.generation is not None:
                generation = request.generation
            else:
                task = (text if code_detected else decision.generation_task or text).strip() or "(unspecified)"
                inferred = language if code_detected and language_conf >= 0.45 else L.UNKNOWN
                generation = GenerationRequest(task[:2000], decision.target_language or mention or inferred,
                                               intent is UserIntent.GENERATE_AND_EXECUTE)
        if intent is UserIntent.GENERATE_AND_EXECUTE and generation is None:
            generation = GenerationRequest("(unspecified)", L.UNKNOWN, True)

        reasons = self._clarification_reasons(intent, origin, code_blocks, prose_blocks, primary, language, language_conf,
                                              order_ambiguous, generation, len(runnable))
        question_text = None
        if reasons:
            first = reasons[0]
            detail = ""
            if first is R.INVALID_CODE:
                bad = next((b for b in code_blocks if b.validation.status is ValidationStatus.INVALID), None)
                if bad is not None and bad.validation.message:
                    where = f", line {bad.validation.line}" if bad.validation.line else ""
                    detail = bad.validation.message + where
            question_text = msg.question(lang, first, intent=intent, detail=detail,
                                         language=_display(language))

        # Execution intent: what the user asked / what Jarvis may propose (never an authorisation).
        if intent in {UserIntent.EXECUTE_CODE, UserIntent.GENERATE_AND_EXECUTE}:
            exec_intent = ExecutionIntent.REQUESTED
        elif intent is UserIntent.CODE_SUBMITTED and not reasons and any(b.is_executable_candidate for b in code_blocks) \
                and origin is SourceOrigin.USER:
            exec_intent = ExecutionIntent.PROPOSED
        else:
            exec_intent = ExecutionIntent.NONE

        validation_pool = [b for b in blocks if b.role in {BlockRole.CODE, BlockRole.PROSE}]
        status = ValidationStatus.NOT_CHECKED
        if validation_pool:
            status = min((b.validation.status for b in validation_pool), key=lambda s: _STATUS_RANK[s])

        decision_obj = cfg.policy.evaluate(
            intent=intent, origin=origin, blocks=blocks, requires_clarification=bool(reasons),
            execution_order_ambiguous=order_ambiguous,
            generation_pending=(intent is UserIntent.GENERATE_AND_EXECUTE and not code_blocks))
        runtime_name = primary.runtime_name if primary and primary.role is BlockRole.CODE else None
        reasoning = self._reasoning(lang, intent, code_blocks, prose_blocks, language, language_conf, status, reasons,
                                    exec_intent, decision, mention, origin, llm_status, order_ambiguous, decision_obj)
        return CodeAnalysis(
            code_detected=code_detected, language=language, language_confidence=round(language_conf, 4), blocks=blocks,
            intent=intent, intent_confidence=round(decision.confidence if intent is decision.intent else 0.6, 4),
            execution_intent=exec_intent, requires_clarification=bool(reasons), validation_status=status,
            runtime_required=bool(runtime_name), origin=origin, reasoning=reasoning, execution_decision=decision_obj,
            clarification_question=question_text, clarification_reasons=tuple(reasons),
            secondary_intents=tuple(i for i in decision.secondary if i is not intent),
            intent_method="llm" if "llm_intent" in decision.cues else "rules",
            mentioned_language=mention if not code_detected else None, runtime_name=runtime_name,
            generation=generation, execution_order=order if len(runnable) > 1 else None,
            execution_order_ambiguous=order_ambiguous, llm_status=llm_status, message_language=lang)

    def _clarification_reasons(self, intent: UserIntent, origin: SourceOrigin, code_blocks: list[CodeBlock],
                               prose_blocks: list[CodeBlock], primary: CodeBlock | None, language: L,
                               language_conf: float, order_ambiguous: bool, generation: GenerationRequest | None,
                               runnable: int) -> list[R]:
        reasons: list[R] = []
        code = bool(code_blocks)
        needs_code = {UserIntent.EXPLAIN_CODE, UserIntent.REVIEW_CODE, UserIntent.DEBUG_CODE, UserIntent.EXECUTE_CODE,
                      UserIntent.CODE_SUBMITTED}
        if intent in needs_code and not code:
            reasons.append(R.NOT_CODE if prose_blocks else R.NO_CODE_FOUND)
        if intent is UserIntent.AMBIGUOUS:
            if not code:
                reasons.append(R.NOT_CODE if prose_blocks else R.NO_CODE_FOUND)
            else:
                reasons.append(R.INTENT_AMBIGUOUS)
        if code and language is L.UNKNOWN and (generation is None or generation.target_language is L.UNKNOWN):
            reasons.append(R.LANGUAGE_UNKNOWN)
        elif code and intent in {UserIntent.CODE_SUBMITTED, UserIntent.EXECUTE_CODE} \
                and language_conf < self.config.confident_language:
            reasons.append(R.LANGUAGE_LOW_CONFIDENCE)
        if intent in {UserIntent.CODE_SUBMITTED, UserIntent.EXECUTE_CODE} and code:
            if any(b.validation.status is ValidationStatus.INVALID for b in code_blocks):
                reasons.append(R.INVALID_CODE)
            if order_ambiguous:
                reasons.append(R.EXECUTION_ORDER_UNCLEAR)
        if intent is UserIntent.GENERATE_AND_EXECUTE and not code and (generation is None or
                                                                       generation.target_language is L.UNKNOWN):
            reasons.append(R.LANGUAGE_UNKNOWN)
        if origin is SourceOrigin.AI_GENERATED and code and intent is UserIntent.GENERATE_AND_EXECUTE:
            if any(b.validation.status is ValidationStatus.INVALID for b in code_blocks):
                reasons.append(R.INVALID_CODE)
            if order_ambiguous:
                reasons.append(R.EXECUTION_ORDER_UNCLEAR)
        # De-duplicate, keep priority order.
        seen: set[R] = set()
        return [r for r in reasons if not (r in seen or seen.add(r))]

    def _reasoning(self, lang: str, intent: UserIntent, code_blocks: list[CodeBlock], prose_blocks: list[CodeBlock],
                   language: L, conf: float, status: ValidationStatus, reasons: list[R], exec_intent: ExecutionIntent,
                   decision: IntentDecision, mention: L | None, origin: SourceOrigin, llm_status: str,
                   order_ambiguous: bool, verdict: ExecutionDecision) -> str:
        parts: list[str] = []
        if code_blocks:
            langs = ", ".join(dict.fromkeys(
                _display(b.language) if b.language is not L.UNKNOWN else msg.text(lang, "unknown_lang")
                for b in code_blocks))
            pct = int(round(conf * 100))
            parts.append(msg.text(lang, "found", n=len(code_blocks), langs=f"{langs}, {msg.text(lang, 'conf', pct=pct)}"))
        else:
            parts.append(msg.text(lang, "none"))
        if mention and not code_blocks and intent not in {UserIntent.GENERATE_CODE, UserIntent.GENERATE_AND_EXECUTE}:
            parts.append(msg.text(lang, "mention", language=_display(mention)))
        if prose_blocks:
            parts.append(msg.text(lang, "prose"))
        if status is ValidationStatus.INVALID:
            parts.append(msg.text(lang, "invalid"))
        if order_ambiguous:
            parts.append(msg.text(lang, "order"))
        parts.append(msg.text(lang, "intent", intent=msg.intent_name(lang, intent)))
        if origin is SourceOrigin.AI_GENERATED:
            parts.append(msg.text(lang, "ai"))
        if llm_status == "accepted":
            parts.append(msg.text(lang, "llm"))
        if exec_intent is ExecutionIntent.PROPOSED:
            parts.append(msg.text(lang, "proposal"))
        elif verdict.status in {DecisionStatus.BLOCKED} and intent in NEVER_EXECUTE_INTENTS | {UserIntent.EXECUTE_CODE}:
            parts.append(msg.text(lang, "blocked"))
        else:
            parts.append(msg.text(lang, "no_exec_policy"))
        return " ".join(parts)

    def _refused_too_large(self, lang: str, origin: SourceOrigin) -> CodeAnalysis:
        return CodeAnalysis(
            code_detected=False, language=L.UNKNOWN, language_confidence=0.0, blocks=(), intent=UserIntent.AMBIGUOUS,
            intent_confidence=0.0, execution_intent=ExecutionIntent.NONE, requires_clarification=True,
            validation_status=ValidationStatus.NOT_CHECKED, runtime_required=False, origin=origin,
            reasoning=msg.question(lang, R.TOO_LARGE),
            execution_decision=ExecutionDecision(DecisionStatus.BLOCKED, False, "message too large to analyse"),
            clarification_question=msg.question(lang, R.TOO_LARGE), clarification_reasons=(R.TOO_LARGE,),
            message_language=lang)


def _display(language: L) -> str:
    return DISPLAY_NAMES.get(language, language.value)


_DEFAULT = CodeAnalyzer()


def analyze_message(message: str, **kwargs) -> CodeAnalysis:
    """Convenience wrapper using a default deterministic analyzer (no LLM)."""
    return _DEFAULT.analyze(message, **kwargs)
