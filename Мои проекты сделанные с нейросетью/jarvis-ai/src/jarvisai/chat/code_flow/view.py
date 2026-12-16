"""Qt-free view model of an execution card: every string shown on a card is computed here (testable)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from jarvisai.chat.code_recognition.languages import DISPLAY_NAMES
from jarvisai.chat.code_recognition.models import CodeLanguage

from .cards import CardState, ExecutionCard, MAX_STORED_OUTPUT

PREVIEW_LINES = 14
PREVIEW_LINE_CHARS = 160
PREVIEW_CHARS = 1_800

_TONE = {
    CardState.DETECTED: "info", CardState.WAITING_CLARIFICATION: "warn", CardState.RUNTIME_UNAVAILABLE: "warn",
    CardState.VALIDATION_FAILED: "error", CardState.DENIED: "warn", CardState.AWAITING_CONFIRMATION: "info",
    CardState.RUNNING: "accent", CardState.SUCCESS: "ok", CardState.FAILED: "error", CardState.TIMEOUT: "error",
    CardState.CANCELLED: "muted", CardState.EXPIRED: "muted", CardState.INTERRUPTED: "warn",
    CardState.REJECTED: "error",
}
_RUNTIME_KEYS = {"available": "card.runtime.available", "not_installed": "card.runtime.not_installed",
                 "invalid": "card.runtime.invalid", "execution_not_supported": "card.runtime.unsupported",
                 "not_executable": "card.runtime.not_executable"}


@dataclass(frozen=True)
class CardView:
    card_id: str
    state: str
    tone: str
    state_label: str
    language_label: str
    source_label: str
    runtime_text: str
    syntax_text: str
    code_preview: str
    code_hidden: str            # "… ещё строк: N" or ""
    stdout: str
    stderr: str
    show_output: bool
    show_stderr: bool
    meta_text: str              # exit code / duration
    note: str                   # user-friendly explanation (never a traceback of the application)
    truncated_note: str
    can_copy: bool
    running: bool


def language_label(card: ExecutionCard) -> str:
    try:
        lang = CodeLanguage(card.language)
    except ValueError:
        return card.language_label or card.language
    if lang is CodeLanguage.OTHER:
        return (card.language_label or "other").strip() or "other"
    if lang is CodeLanguage.UNKNOWN:
        return card.language_label or "?"
    return DISPLAY_NAMES.get(lang, lang.value)


def code_preview(code: str) -> tuple[str, int]:
    lines = str(code or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    shown: list[str] = []
    total = 0
    for line in lines[:PREVIEW_LINES]:
        line = line.expandtabs(4)
        if len(line) > PREVIEW_LINE_CHARS:
            line = line[:PREVIEW_LINE_CHARS] + "…"
        if total + len(line) > PREVIEW_CHARS:
            break
        shown.append(line)
        total += len(line) + 1
    return "\n".join(shown), max(0, len(lines) - len(shown))


def _note(card: ExecutionCard, t: Callable[[str], str]) -> str:
    s = card.state
    if s is CardState.CANCELLED:
        return t("card.note.declined") if card.cancel_reason == "declined" else t("card.note.cancelled")
    if s is CardState.INTERRUPTED:
        return t("card.note.shutdown") if card.cancel_reason == "shutdown" else t("card.note.interrupted")
    if s is CardState.EXPIRED:
        return t("card.note.expired")
    if s is CardState.TIMEOUT:
        return t("card.note.timeout")
    if s in (CardState.DENIED, CardState.RUNTIME_UNAVAILABLE, CardState.REJECTED, CardState.FAILED,
             CardState.VALIDATION_FAILED) and card.error_code:
        text = t(f"error.{card.error_code}")
        return text if text != f"error.{card.error_code}" else ""
    return ""


def build_view(card: ExecutionCard, t: Callable[[str], str]) -> CardView:
    preview, hidden = code_preview(card.code)
    if card.validation_ok is True:
        syntax = t("card.syntax.ok")
    elif card.validation_ok is False:
        detail = card.validation_message.strip()
        if card.validation_line:
            detail = (t("card.line").format(n=card.validation_line) + (": " + detail if detail else ""))
        syntax = t("card.syntax.failed") + (f" ({detail})" if detail else "")
    else:
        syntax = t("card.syntax.unchecked")
    runtime_name = card.runtime_id or language_label(card)
    status_key = _RUNTIME_KEYS.get(card.runtime_status, "")
    runtime = runtime_name + (f" {card.runtime_version}" if card.runtime_version else "")
    runtime = f"{runtime} — {t(status_key)}" if status_key else runtime
    meta: list[str] = []
    started = card.state in (CardState.SUCCESS, CardState.FAILED, CardState.TIMEOUT, CardState.CANCELLED) \
        or card.exit_code is not None
    if card.exit_code is not None:
        meta.append(f"{t('card.exit')}: {card.exit_code}")
    if card.duration_s is not None and started:
        meta.append(f"{t('card.duration')}: {card.duration_s:.2f} {t('card.sec')}")
    finished = card.state in (CardState.SUCCESS, CardState.FAILED, CardState.TIMEOUT, CardState.CANCELLED)
    show_output = bool(card.stdout) or (card.state is CardState.SUCCESS)
    stdout = card.stdout if card.stdout else (t("card.no_output") if card.state is CardState.SUCCESS else "")
    truncated = ""
    if card.stdout_truncated or card.stderr_truncated or len(card.stdout) >= MAX_STORED_OUTPUT:
        truncated = t("card.truncated")
    return CardView(
        card_id=card.card_id, state=card.state.value, tone=_TONE[card.state],
        state_label=t(f"card.state.{card.state.value}"), language_label=language_label(card),
        source_label=t("card.source.ai") if card.origin == "ai_generated" else t("card.source.user"),
        runtime_text=runtime, syntax_text=syntax, code_preview=preview,
        code_hidden=t("card.more_lines").format(n=hidden) if hidden else "",
        stdout=stdout, stderr=card.stderr, show_output=show_output and finished or bool(card.stdout),
        show_stderr=bool(card.stderr), meta_text="  ·  ".join(meta), note=_note(card, t),
        truncated_note=truncated, can_copy=bool(card.code), running=card.state is CardState.RUNNING)


# ---------------------------------------------------------------------------------------------
# Message segmentation (fenced code blocks in chat bubbles). Display only: nothing here executes code.
import re  # noqa: E402

_FENCE = re.compile(r"```([^\n`]*)\n(.*?)```", re.DOTALL)


def split_message_segments(text: str) -> list[tuple[str, str, str]]:
    """Split a chat message into ("text", "", body) and ("code", label, body) segments.

    An unterminated fence stays ordinary text, so partial output never swallows the rest of the message.
    """
    value = str(text or "")
    out: list[tuple[str, str, str]] = []
    pos = 0
    for match in _FENCE.finditer(value):
        before = value[pos:match.start()]
        if before.strip():
            out.append(("text", "", before.strip("\n")))
        out.append(("code", match.group(1).strip()[:24], match.group(2).rstrip("\n")))
        pos = match.end()
    rest = value[pos:]
    if rest.strip():
        out.append(("text", "", rest.strip("\n")))
    return out or [("text", "", value)]
