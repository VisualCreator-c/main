"""Typed, documented result structures for Stage 6.4A code recognition.

Nothing in this module executes, compiles or imports user code. All structures are
immutable value objects that validate their own invariants on construction.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

SCHEMA_VERSION = 1


class CodeLanguage(str, Enum):
    """Language a block was recognised as. Recognition is NOT runtime availability."""
    PYTHON = "python"
    JAVASCRIPT = "javascript"
    TYPESCRIPT = "typescript"
    POWERSHELL = "powershell"
    BASH = "bash"
    BATCH = "batch"
    C = "c"
    CPP = "cpp"
    CSHARP = "csharp"
    JAVA = "java"
    GO = "go"
    RUST = "rust"
    PHP = "php"
    RUBY = "ruby"
    HTML = "html"
    CSS = "css"
    JSON = "json"
    SQL = "sql"
    XML = "xml"
    YAML = "yaml"
    #: Identified only through an explicit label/extension (e.g. ``lua``); the name is in
    #: ``CodeBlock.language_label``. Never produced by content heuristics.
    OTHER = "other"
    #: Could not be identified reliably. Callers must ask for clarification.
    UNKNOWN = "unknown"


class BlockRole(str, Enum):
    CODE = "code"      # source code
    OUTPUT = "output"  # console output / logs / plain text sample (never executable)
    PROSE = "prose"    # fenced or detected text that is ordinary language, not code


class DetectionMethod(str, Enum):
    FENCE_LABEL = "fence_label"
    FILE_EXTENSION = "file_extension"
    SHEBANG = "shebang"
    CONTENT = "content"            # syntax patterns + lexical/structural heuristics
    CONTENT_OVERRIDE = "content_override"  # fence label contradicted by strong content evidence
    LLM = "llm"
    NONE = "none"


class UserIntent(str, Enum):
    ORDINARY_CHAT = "ordinary_chat"
    CODE_SUBMITTED = "code_submitted"
    EXPLAIN_CODE = "explain_code"
    REVIEW_CODE = "review_code"
    DEBUG_CODE = "debug_code"
    GENERATE_CODE = "generate_code"
    GENERATE_AND_EXECUTE = "generate_and_execute"
    EXECUTE_CODE = "execute_code"
    AMBIGUOUS = "ambiguous"


#: Intents that must never lead to execution (Stage 6.4A policy, rule 9).
NEVER_EXECUTE_INTENTS = frozenset({
    UserIntent.ORDINARY_CHAT, UserIntent.EXPLAIN_CODE, UserIntent.REVIEW_CODE,
    UserIntent.DEBUG_CODE, UserIntent.GENERATE_CODE, UserIntent.AMBIGUOUS,
})


class ExecutionIntent(str, Enum):
    NONE = "none"            # nobody asked for execution and none is proposed
    PROPOSED = "proposed"    # Jarvis may OFFER to run it later; the user did not ask
    REQUESTED = "requested"  # the user explicitly asked to run it (still needs confirmation)


class ValidationStatus(str, Enum):
    VALID = "valid"              # a real parser accepted the source (Python ast, JSON)
    PLAUSIBLE = "plausible"      # only heuristic checks (brackets/quotes/tags) passed
    INVALID = "invalid"          # a parser or structural check found a definite error
    NOT_CHECKED = "not_checked"  # no validator / unknown language / not code


class SourceOrigin(str, Enum):
    USER = "user"
    AI_GENERATED = "ai_generated"


class ClarificationReason(str, Enum):
    NO_CODE_FOUND = "no_code_found"
    LANGUAGE_UNKNOWN = "language_unknown"
    LANGUAGE_LOW_CONFIDENCE = "language_low_confidence"
    INTENT_AMBIGUOUS = "intent_ambiguous"
    EXECUTION_ORDER_UNCLEAR = "execution_order_unclear"
    INVALID_CODE = "invalid_code"
    NOT_CODE = "not_code"
    TOO_LARGE = "too_large"


class DecisionStatus(str, Enum):
    NOT_APPLICABLE = "not_applicable"            # nothing to run for this intent
    BLOCKED = "blocked"                          # must not run (ambiguous/invalid/never-execute)
    NEEDS_CONFIRMATION = "needs_confirmation"    # a future stage must ask the user first
    CONFIRMATION_WAIVED = "confirmation_waived"  # only user code + explicit opt-in setting


def _check_unit(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.0 <= float(value) <= 1.0:
        raise ValueError(f"{name} must be a number in [0, 1], got {value!r}")


@dataclass(frozen=True)
class ValidationResult:
    """Outcome of a syntax validation. ``message`` is a short diagnostic (never source text)."""
    status: ValidationStatus
    message: str = ""
    line: int | None = None
    column: int | None = None
    validator: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.status, ValidationStatus):
            raise ValueError("status must be a ValidationStatus")
        if self.line is not None and self.line < 1:
            raise ValueError("line is 1-based")


@dataclass(frozen=True)
class LanguageDetection:
    """Result of language identification for one source text.

    ``confidence`` is in [0, 1]. ``unknown`` results always have ``confidence < 0.4``.
    ``looks_like_prose`` means the text resembles ordinary language rather than code.
    """
    language: CodeLanguage
    confidence: float
    method: DetectionMethod
    language_label: str = ""
    evidence: tuple[str, ...] = ()
    alternatives: tuple[tuple[CodeLanguage, float], ...] = ()
    looks_like_prose: bool = False

    def __post_init__(self) -> None:
        _check_unit("confidence", self.confidence)
        if self.language is CodeLanguage.UNKNOWN and self.confidence >= 0.4:
            raise ValueError("an unknown language cannot carry confidence >= 0.4")


@dataclass(frozen=True)
class CodeBlock:
    """One code region found in a message.

    ``source`` is the EXACT text of the code (indentation, comments, string literals, Unicode,
    line endings), without the surrounding fence. ``raw`` is the exact original text including
    the fence lines; ``message[start:end] == raw`` always holds. Neither is ever normalised.
    """
    index: int
    source: str
    raw: str
    start: int
    end: int
    language: CodeLanguage
    language_confidence: float
    detection_method: DetectionMethod
    role: BlockRole = BlockRole.CODE
    fenced: bool = True
    terminated: bool = True              # False for a fence that was never closed
    fence_label: str = ""                # label as written after the opening fence
    filename: str = ""                   # file name hint (fence info string, preceding line)
    language_label: str = ""             # name for CodeLanguage.OTHER, e.g. "lua"
    line_ending: str = "none"            # "lf" | "crlf" | "cr" | "mixed" | "none"
    evidence: tuple[str, ...] = ()
    validation: ValidationResult = field(default_factory=lambda: ValidationResult(ValidationStatus.NOT_CHECKED))
    looks_like_prose: bool = False
    inline: bool = False                 # True for a `single-backtick` span
    dependencies: tuple[int, ...] = ()   # indices of blocks this block appears to depend on
    runtime_required: bool = False
    runtime_name: str | None = None

    def __post_init__(self) -> None:
        _check_unit("language_confidence", self.language_confidence)
        if self.index < 0 or self.start < 0 or self.end < self.start:
            raise ValueError("invalid block position")
        if self.line_ending not in {"lf", "crlf", "cr", "mixed", "none"}:
            raise ValueError("invalid line_ending")
        if self.index in self.dependencies:
            raise ValueError("a block cannot depend on itself")

    @property
    def is_executable_candidate(self) -> bool:
        """True when this block is source in a language that would need a runtime.

        This says nothing about whether that runtime is installed."""
        return self.role is BlockRole.CODE and self.runtime_required and not self.inline


@dataclass(frozen=True)
class GenerationRequest:
    """A request to WRITE code (no code exists yet). Prepared for a later stage."""
    task: str
    target_language: CodeLanguage
    execute_after: bool

    def __post_init__(self) -> None:
        if not self.task.strip():
            raise ValueError("task must not be empty")


@dataclass(frozen=True)
class ExecutionDecision:
    """Stage 6.4A execution policy verdict. ``executable_now`` is ALWAYS False in this stage."""
    status: DecisionStatus
    requires_confirmation: bool
    reason: str
    executable_now: bool = False

    def __post_init__(self) -> None:
        if self.executable_now:
            raise ValueError("Stage 6.4A never executes code")
        if self.status is DecisionStatus.CONFIRMATION_WAIVED and self.requires_confirmation:
            raise ValueError("a waived confirmation cannot also be required")
        if self.status is DecisionStatus.NEEDS_CONFIRMATION and not self.requires_confirmation:
            raise ValueError("needs_confirmation implies requires_confirmation")


@dataclass(frozen=True)
class CodeAnalysis:
    """Stable result of analysing one chat message. Field meanings:

    schema_version       Result schema version (int).
    code_detected        True when at least one block is genuine source code. A fence that merely
                         wraps ordinary prose does NOT count.
    language             Primary language (the most confident code block), ``UNKNOWN`` when none
                         could be identified reliably. Recognition != runtime availability.
    language_confidence  Confidence in ``language``, [0, 1]; 0.0 when there is no code.
    mentioned_language   Language named in the prose ("fix this JavaScript program") when no code
                         accompanies it. A hint only, never treated as detection.
    blocks               All blocks in message order, each analysed independently.
    intent / intent_confidence / intent_method
                         What the user wants; confidence [0, 1]; "rules" or "llm".
    secondary_intents    Other intents whose cues were also present (diagnostic).
    execution_intent     NONE / PROPOSED (Jarvis may offer) / REQUESTED (user asked).
                         Always NONE for explain/review/debug/generate/ambiguous/ordinary intents.
    requires_clarification / clarification_question / clarification_reasons
                         When True a question (in the user's language) is provided and nothing may
                         proceed until it is answered.
    validation_status    Worst status over all code blocks (invalid > not_checked > plausible > valid).
    runtime_required     True if the primary language needs an interpreter/compiler. Says nothing
                         about whether one is installed.
    runtime_name         Name of that runtime (e.g. "python", "node") or None.
    origin               USER or AI_GENERATED.
    generation           Prepared request when the user asked Jarvis to write code.
    execution_order      Unique, dependency-derived order of block indices, or None.
    execution_order_ambiguous
                         True when several runnable blocks exist and the order is unclear.
    execution_decision   Policy verdict (never executable in 6.4A).
    reasoning            Short, UI-safe summary of how the result was reached. It never contains
                         model reasoning or user source code.
    llm_status           "not_used" | "unavailable" | "rejected" | "accepted".
    message_language     "ru" | "en" | "other" - language of the user's prose.
    """
    code_detected: bool
    language: CodeLanguage
    language_confidence: float
    blocks: tuple[CodeBlock, ...]
    intent: UserIntent
    intent_confidence: float
    execution_intent: ExecutionIntent
    requires_clarification: bool
    validation_status: ValidationStatus
    runtime_required: bool
    origin: SourceOrigin
    reasoning: str
    execution_decision: ExecutionDecision
    clarification_question: str | None = None
    clarification_reasons: tuple[ClarificationReason, ...] = ()
    secondary_intents: tuple[UserIntent, ...] = ()
    intent_method: str = "rules"
    mentioned_language: CodeLanguage | None = None
    runtime_name: str | None = None
    generation: GenerationRequest | None = None
    execution_order: tuple[int, ...] | None = None
    execution_order_ambiguous: bool = False
    llm_status: str = "not_used"
    message_language: str = "en"
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self) -> None:
        _check_unit("language_confidence", self.language_confidence)
        _check_unit("intent_confidence", self.intent_confidence)
        if self.llm_status not in {"not_used", "unavailable", "rejected", "accepted"}:
            raise ValueError("invalid llm_status")
        if self.message_language not in {"ru", "en", "other"}:
            raise ValueError("invalid message_language")
        if self.requires_clarification and not (self.clarification_question or "").strip():
            raise ValueError("requires_clarification needs a clarification_question")
        if not self.requires_clarification and self.clarification_question:
            raise ValueError("clarification_question without requires_clarification")
        if self.intent in NEVER_EXECUTE_INTENTS and self.execution_intent is not ExecutionIntent.NONE:
            raise ValueError(f"{self.intent.value} must not carry an execution intent")
        if self.intent in {UserIntent.EXECUTE_CODE, UserIntent.GENERATE_AND_EXECUTE} \
                and self.execution_intent is not ExecutionIntent.REQUESTED:
            raise ValueError("execute intents must carry ExecutionIntent.REQUESTED")
        if self.intent is UserIntent.CODE_SUBMITTED and self.execution_intent is ExecutionIntent.REQUESTED:
            raise ValueError("code_submitted cannot carry a user execution request")
        if self.intent is UserIntent.GENERATE_AND_EXECUTE and self.generation is None:
            raise ValueError("generate_and_execute needs a generation request")
        if self.origin is SourceOrigin.AI_GENERATED and self.execution_decision.status is DecisionStatus.CONFIRMATION_WAIVED:
            raise ValueError("AI-generated code always requires confirmation")
        if self.requires_clarification and self.execution_decision.status in {
                DecisionStatus.NEEDS_CONFIRMATION, DecisionStatus.CONFIRMATION_WAIVED}:
            raise ValueError("an analysis that needs clarification can never be runnable")
        if not self.code_detected and self.execution_decision.status in {
                DecisionStatus.NEEDS_CONFIRMATION, DecisionStatus.CONFIRMATION_WAIVED} \
                and self.intent is not UserIntent.GENERATE_AND_EXECUTE:
            raise ValueError("no detected code, nothing to run")

    @property
    def languages(self) -> tuple[CodeLanguage, ...]:
        seen: list[CodeLanguage] = []
        for block in self.blocks:
            if block.role is BlockRole.CODE and block.language not in seen:
                seen.append(block.language)
        return tuple(seen)

    @property
    def code_blocks(self) -> tuple[CodeBlock, ...]:
        return tuple(b for b in self.blocks if b.role is BlockRole.CODE)

    def to_dict(self, *, include_source: bool = False) -> dict[str, Any]:
        """JSON-serialisable view. Source text is omitted unless ``include_source``."""
        def block(b: CodeBlock) -> dict[str, Any]:
            data: dict[str, Any] = {
                "index": b.index, "language": b.language.value, "language_label": b.language_label,
                "confidence": round(b.language_confidence, 3), "method": b.detection_method.value,
                "role": b.role.value, "fenced": b.fenced, "terminated": b.terminated,
                "start": b.start, "end": b.end, "length": len(b.source), "filename": b.filename,
                "validation": {"status": b.validation.status.value, "message": b.validation.message,
                               "line": b.validation.line, "column": b.validation.column},
                "dependencies": list(b.dependencies), "runtime_required": b.runtime_required,
                "runtime_name": b.runtime_name, "looks_like_prose": b.looks_like_prose,
                "inline": b.inline, "evidence": list(b.evidence),
            }
            if include_source:
                data["source"] = b.source
            return data
        return {
            "schema_version": self.schema_version, "code_detected": self.code_detected,
            "language": self.language.value, "language_confidence": round(self.language_confidence, 3),
            "mentioned_language": self.mentioned_language.value if self.mentioned_language else None,
            "blocks": [block(b) for b in self.blocks], "intent": self.intent.value,
            "intent_confidence": round(self.intent_confidence, 3), "intent_method": self.intent_method,
            "secondary_intents": [i.value for i in self.secondary_intents],
            "execution_intent": self.execution_intent.value,
            "requires_clarification": self.requires_clarification,
            "clarification_question": self.clarification_question,
            "clarification_reasons": [r.value for r in self.clarification_reasons],
            "validation_status": self.validation_status.value, "runtime_required": self.runtime_required,
            "runtime_name": self.runtime_name, "origin": self.origin.value,
            "generation": None if self.generation is None else {
                "task": self.generation.task, "target_language": self.generation.target_language.value,
                "execute_after": self.generation.execute_after},
            "execution_order": None if self.execution_order is None else list(self.execution_order),
            "execution_order_ambiguous": self.execution_order_ambiguous,
            "execution_decision": {"status": self.execution_decision.status.value,
                                   "requires_confirmation": self.execution_decision.requires_confirmation,
                                   "executable_now": False, "reason": self.execution_decision.reason},
            "reasoning": self.reasoning, "llm_status": self.llm_status,
            "message_language": self.message_language,
        }
