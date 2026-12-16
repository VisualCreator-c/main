"""Prose-vs-code heuristics shared by language detection and unfenced code extraction.

Bilingual (English / Russian). Purely lexical: no execution, no model.
"""
from __future__ import annotations

import re

_CODE_SYMBOLS = frozenset("(){}[];=<>$\\|&*+^~@#`%")
_MAX_LINE = 400
_WORD_RX = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")
_STOPWORDS = frozenset((
    # English
    "the a an is are was were be been am i you he she it we they me my your our this that these those "
    "to of in on at for with and or but not no yes if then so how what why when where who which can could "
    "would should will do does did have has had hello hi hey please thanks thank help need want like just "
    "about from as by into some any very also there here ok okay good bad great today now "
    # Russian
    "и в во не на я ты он она оно мы вы они мне мой моя это этот эта эти что как почему когда где кто "
    "который для с со но или да нет если то так же бы ли уже еще ещё есть быть был была были будет "
    "привет здравствуйте пожалуйста спасибо помоги помогите нужно хочу можно можешь могу тебя тебе вас "
    "меня как-то очень просто сегодня сейчас хорошо плохо там тут"
).split())

_CODE_START = re.compile(
    r"^\s*(?:import|from|def|class|return|print|echo|select|insert|update|delete|create|drop|alter|var|let|"
    r"const|function|public|private|protected|static|using|namespace|package|include|struct|enum|typedef|"
    r"fn|func|use|sub|end|fi|done|elif|else|try|except|finally|catch|throw|raise|yield|await|async|"
    r"param|set|rem|goto|call|local|export|source|sudo|cd|ls|rm|cp|mv|cat|grep|git|pip|npm|docker)\b", re.IGNORECASE)


def _is_sentence(line: str) -> bool:
    s = line.strip()[:_MAX_LINE]
    if not s or not s[0].isalpha() or s.endswith((":", "{", ";")):
        return False
    if any(ch in _CODE_SYMBOLS for ch in s):
        return False
    words = _WORD_RX.findall(s)
    if len(words) < 2:
        return False
    stop = sum(1 for w in words if w.lower() in _STOPWORDS)
    if _CODE_START.match(s) and stop <= 1 and len(words) <= 4:
        return False
    if stop >= 1:
        return True
    return len(words) >= 4 and s[-1] in ".?!…" and not _CODE_START.match(s)


def is_instruction_header(line: str) -> bool:
    body = line.strip()
    if not body.endswith(":") or len(body) > _MAX_LINE:
        return False
    heading = body[:-1]
    return _is_sentence(heading) or bool(re.fullmatch(
        r"(?:[^\W\d_]+\s+)+(?:код|скрипт|программу|функцию|code|script|program|function)", heading, re.I))


def prose_ratio(text: str) -> float:
    """Fraction of non-blank lines that read like natural-language sentences (0.0-1.0)."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return 0.0
    return sum(1 for ln in lines[:400] if _is_sentence(ln)) / min(len(lines), 400)


_STARTERS = (
    re.compile(r"^\s*(?:from\s+[\w.]+\s+import\s|import\s+[\w.{*,\s]+(?:\s+from\s+['\"][^'\"]+['\"]|;|\s+as\s+\w+)?\s*$)"),
    re.compile(r"^\s*(?:async\s+)?(?:def|class|function|fn|func|interface|enum|struct|namespace|package)\s+\w"),
    re.compile(r"^\s*(?:public|private|protected|static|final|abstract)\s+[\w<>\[\],\s]+[\w)]"),
    re.compile(r"^\s*(?:const|let|var|val)\s+[\w$]+\s*(?:[:=;]|$)"),
    re.compile(r"^\s*#\s*(?:include|define|pragma|ifn?def|endif)\b"),
    re.compile(r"^\s*(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|CREATE\s+(?:TABLE|INDEX|VIEW)|DROP\s+TABLE|ALTER\s+TABLE)\b"),
    re.compile(r"^\s*(?:select\s+[\w*,.\s()]+\s+from\s+\w)", re.IGNORECASE),
    re.compile(r"^\s*</?[A-Za-z][\w-]*(?:\s[^<>]*)?/?>"),
    re.compile(r"^\s*<!DOCTYPE|^\s*<\?(?:php|xml)", re.IGNORECASE),
    re.compile(r"^\s*(?:if|elif|else if|for|while|switch|try|catch|except|with)\b[^\n]*[:{]\s*$"),
    re.compile(r"^\s*(?:else|try|finally|do)\s*[:{]?\s*$"),
    re.compile(r"^\s*(?:return|yield|raise|throw|break|continue|pass)\b(?:\s+\S[^\n]*)?[;]?\s*$"),
    re.compile(r"^\s*\$[A-Za-z_]\w*\s*(?:=|\+=|\.|->|\[)"),
    re.compile(r"^\s*[A-Z][a-z]+-[A-Z]\w+"),
    re.compile(r"^\s*(?:@echo|setlocal|goto|rem)\b", re.IGNORECASE),
    re.compile(r"^\s*(?:@\w+|#!)"),
    re.compile(r"^>>>\s"),
    re.compile(r"^\s*(?:sudo\s+)?(?:echo|cd|ls|grep|chmod|mkdir|rm|cp|mv|export|source|curl|wget|apt(?:-get)?|pip3?|npm|git|docker|python3?|node)\s+\S"),
)
_ASSIGN = re.compile(r"^\s*[\w$.\[\]'\"]+\s*(?:[-+*/%|&^]|//|\*\*|<<|>>)?=(?!=)\s*\S")
_CALL = re.compile(r"[\w$.]+\s*\([^\n]*\)\s*[;:{]?\s*$")
_COMMENT = re.compile(r"^\s*(?://|/\*|\*/|\*\s|#\s|--\s|<!--|\"\"\"|''')")


def line_codeness(line: str) -> float | None:
    """Score how much one line looks like code. ``None`` for blank lines.

    >= 2.0 is treated as code-like, <= -1.0 as clear prose.
    """
    s = line.rstrip("\r\n")[:_MAX_LINE]  # bounded: regexes below must stay linear on huge lines
    if not s.strip():
        return None
    stripped = s.strip()
    score = 0.0
    if any(rx.match(s) for rx in _STARTERS):
        score += 2.2
    if stripped[-1] in ";{}" or stripped.endswith(("):", "]:", "});", ") {", "=>")):
        score += 1.6
    elif stripped.endswith(":") and len(stripped.split()) <= 6:
        score += 0.8
    if _ASSIGN.match(s):
        score += 1.5
    if _CALL.search(stripped) and not _is_sentence(stripped):
        score += 1.5
    if _COMMENT.match(s):
        score += 1.2
    density = sum(1 for ch in stripped if ch in _CODE_SYMBOLS) / max(1, len(stripped))
    if density >= 0.08:
        score += 1.2
    if (s.startswith(("    ", "\t")) or s.startswith("  ")) and score > 0:
        score += 0.8
    if _is_sentence(stripped):
        score -= 3.0
    return score


def is_codey(line: str) -> bool | None:
    value = line_codeness(line)
    return None if value is None else value >= 2.0
