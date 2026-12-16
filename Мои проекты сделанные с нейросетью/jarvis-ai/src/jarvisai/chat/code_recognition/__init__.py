"""Stage 6.4A - code recognition (detection, extraction, classification, analysis).

UI-independent. Detection/classification only: nothing in this package executes code.
"""
from .analyzer import AnalyzerConfig, CodeAnalyzer, analyze_message, detect_message_language
from .detectors import detect_language
from .extraction import Extraction, RawBlock, extract
from .intent import IntentDecision, classify_intent
from .llm_assist import (IntentLLM, LlmResponseError, LlmVerdict, LocalModelIntentLLM, parse_llm_response)
from .models import (BlockRole, ClarificationReason, CodeAnalysis, CodeBlock, CodeLanguage, DecisionStatus,
                     DetectionMethod, ExecutionDecision, ExecutionIntent, GenerationRequest, LanguageDetection,
                     SCHEMA_VERSION, SourceOrigin, UserIntent, ValidationResult, ValidationStatus)
from .policy import ExecutionPolicy
from .validation import SyntaxValidator, ValidatorRegistry, default_registry

__all__ = [
    "AnalyzerConfig", "BlockRole", "ClarificationReason", "CodeAnalysis", "CodeAnalyzer", "CodeBlock", "CodeLanguage",
    "DecisionStatus", "DetectionMethod", "ExecutionDecision", "ExecutionIntent", "ExecutionPolicy", "Extraction",
    "GenerationRequest", "IntentDecision", "IntentLLM", "LanguageDetection", "LlmResponseError", "LlmVerdict",
    "LocalModelIntentLLM", "RawBlock", "SCHEMA_VERSION", "SourceOrigin", "SyntaxValidator", "UserIntent",
    "ValidationResult", "ValidationStatus", "ValidatorRegistry", "analyze_message", "classify_intent",
    "default_registry", "detect_language", "detect_message_language", "extract", "parse_llm_response",
]
