"""Syntax validation interfaces and the default validators.

Validators only PARSE or scan text. They never execute, import, compile-and-run or evaluate
the source. Python uses ``ast.parse`` (parse only), JSON uses ``json.loads``; everything else uses
bracket / quote / tag balance checks that can report ``PLAUSIBLE`` or ``INVALID`` but never ``VALID``
(a heuristic is not a parser). Languages without a validator report ``NOT_CHECKED``.
"""
from __future__ import annotations

import ast
import json
import warnings
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Iterable, Protocol, runtime_checkable

from .models import CodeLanguage as L, ValidationResult, ValidationStatus as S

MAX_VALIDATE_CHARS = 200_000


@runtime_checkable
class SyntaxValidator(Protocol):
    """Interface for a per-language syntax validator (implement to plug in a real parser)."""
    languages: frozenset[L]

    def validate(self, source: str) -> ValidationResult: ...


class PythonSyntaxValidator:
    languages = frozenset({L.PYTHON})

    def validate(self, source: str) -> ValidationResult:
        if len(source) > MAX_VALIDATE_CHARS:
            return ValidationResult(S.NOT_CHECKED, "source too large to validate", validator="python-ast")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ast.parse(source, mode="exec")  # parse only: nothing is compiled to a code object or run
        except SyntaxError as exc:
            return ValidationResult(S.INVALID, f"{type(exc).__name__}: {exc.msg}", exc.lineno, exc.offset,
                                    "python-ast")
        except (ValueError, RecursionError, MemoryError) as exc:
            return ValidationResult(S.INVALID, f"unparseable source ({type(exc).__name__})", validator="python-ast")
        return ValidationResult(S.VALID, "parsed by the Python grammar", validator="python-ast")


class JsonSyntaxValidator:
    languages = frozenset({L.JSON})

    def validate(self, source: str) -> ValidationResult:
        if len(source) > MAX_VALIDATE_CHARS:
            return ValidationResult(S.NOT_CHECKED, "source too large to validate", validator="json")
        try:
            json.loads(source)
        except json.JSONDecodeError as exc:
            return ValidationResult(S.INVALID, f"JSON error: {exc.msg}", exc.lineno, exc.colno, "json")
        except (ValueError, RecursionError):
            return ValidationResult(S.INVALID, "unparseable JSON", validator="json")
        return ValidationResult(S.VALID, "parsed as JSON", validator="json")


@dataclass(frozen=True)
class _Syntax:
    line_comments: tuple[str, ...] = ()
    block_comment: tuple[str, str] | None = None
    quotes: str = "\"'"
    check_brackets: bool = True
    rust_chars: bool = False  # `'a` lifetimes: only treat 'x' / '\x' as char literals


_SYNTAX: dict[L, _Syntax] = {
    L.JAVASCRIPT: _Syntax(("//",), ("/*", "*/"), "\"'`"),
    L.TYPESCRIPT: _Syntax(("//",), ("/*", "*/"), "\"'`"),
    L.C: _Syntax(("//",), ("/*", "*/"), "\"'"),
    L.CPP: _Syntax(("//",), ("/*", "*/"), "\"'"),
    L.JAVA: _Syntax(("//",), ("/*", "*/"), "\"'"),
    L.CSHARP: _Syntax(("//",), ("/*", "*/"), "\"'"),
    L.GO: _Syntax(("//",), ("/*", "*/"), "\"'`"),
    L.RUST: _Syntax(("//",), ("/*", "*/"), "\"", rust_chars=True),
    L.PHP: _Syntax(("//", "#"), ("/*", "*/"), "\"'"),
    L.CSS: _Syntax((), ("/*", "*/"), "\"'"),
    L.SQL: _Syntax(("--",), ("/*", "*/"), "\"'`"),
    L.POWERSHELL: _Syntax(("#",), ("<#", "#>"), "\"'"),
    # Shell `case` patterns use unbalanced ")" so only quotes are checked.
    L.BASH: _Syntax(("#",), None, "\"'", check_brackets=False),
}
_PAIRS = {")": "(", "]": "[", "}": "{"}


class BracketBalanceValidator:
    """Heuristic validator: balanced brackets and terminated strings/comments.

    Reports ``INVALID`` for a definite structural error, otherwise ``PLAUSIBLE`` - never ``VALID``.
    Regex literals containing quotes/brackets can cause a false ``INVALID``; that errs on the safe side.
    """
    languages = frozenset(_SYNTAX)

    def __init__(self, language: L) -> None:
        self._syntax = _SYNTAX[language]
        self.languages = frozenset({language})
        self._name = f"balance:{language.value}"

    def validate(self, source: str) -> ValidationResult:
        if len(source) > MAX_VALIDATE_CHARS:
            return ValidationResult(S.NOT_CHECKED, "source too large to validate", validator=self._name)
        syn, text = self._syntax, source
        if self._name.endswith(("bash", "powershell")) and ("<<" in text or '@"' in text or "@'" in text):
            if self._name.endswith("bash") and "<<" in text:
                return ValidationResult(S.PLAUSIBLE, "here-document present; structure not checked", validator=self._name)
            if '@"' in text or "@'" in text:
                return ValidationResult(S.PLAUSIBLE, "here-string present; structure not checked", validator=self._name)
        stack: list[tuple[str, int, int]] = []
        i, n, line, col = 0, len(text), 1, 1

        def advance(k: int = 1) -> None:
            nonlocal i, line, col
            for _ in range(k):
                if i < n and text[i] == "\n":
                    line, col = line + 1, 1
                else:
                    col += 1
                i += 1

        while i < n:
            ch = text[i]
            if syn.block_comment and text.startswith(syn.block_comment[0], i):
                end = text.find(syn.block_comment[1], i + len(syn.block_comment[0]))
                if end < 0:
                    return ValidationResult(S.INVALID, "unterminated block comment", line, col, self._name)
                advance(end + len(syn.block_comment[1]) - i)
                continue
            if any(text.startswith(tok, i) for tok in syn.line_comments) and (
                    ch != "#" or i == 0 or text[i - 1] in " \t\n;|&(" ):
                end = text.find("\n", i)
                advance((n if end < 0 else end) - i)
                continue
            if ch in syn.quotes or (syn.rust_chars and ch == "'"):
                if syn.rust_chars and ch == "'":
                    m = text[i:i + 4]
                    if len(m) >= 3 and (m[2] == "'" and m[1] != "\\" or (m[1] == "\\" and len(m) == 4 and m[3] == "'")):
                        advance(3 if m[2] == "'" and m[1] != "\\" else 4)
                    else:
                        advance()
                    continue
                start_line, start_col, j = line, col, i + 1
                multiline = ch == "`" or (self._name.endswith(("powershell", "bash", "sql", "php")) and ch in "\"'")
                no_escape = self._name.endswith(("sql", "powershell")) or (ch == "'" and self._name.endswith("bash"))
                while j < n:
                    c = text[j]
                    if c == "\\" and not no_escape:
                        j += 2
                        continue
                    if c == ch:
                        if self._name.endswith(("sql", "powershell")) and text[j + 1:j + 2] == ch:
                            j += 2  # doubled quote escapes ('' in SQL, "" / '' in PowerShell)
                            continue
                        break
                    if c == "\n" and not multiline:
                        return ValidationResult(S.INVALID, "unterminated string literal", start_line, start_col, self._name)
                    j += 1
                else:
                    return ValidationResult(S.INVALID, "unterminated string literal", start_line, start_col, self._name)
                advance(j + 1 - i)
                continue
            if syn.check_brackets:
                if ch in "([{":
                    stack.append((ch, line, col))
                elif ch in ")]}":
                    if not stack or stack[-1][0] != _PAIRS[ch]:
                        return ValidationResult(S.INVALID, f"unmatched '{ch}'", line, col, self._name)
                    stack.pop()
            advance()
        if stack:
            ch, ln, cl = stack[-1]
            return ValidationResult(S.INVALID, f"unclosed '{ch}'", ln, cl, self._name)
        return ValidationResult(S.PLAUSIBLE, "balanced brackets and strings (heuristic check only)", validator=self._name)


_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_OPTIONAL_CLOSE = frozenset("li p td th tr tbody thead tfoot option dt dd body html head colgroup".split())


class _TagCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.tags = 0
        self.stray: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.tags += 1
        if tag not in _VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.tags += 1

    def handle_endtag(self, tag):
        if tag in self.stack:
            while self.stack and self.stack[-1] != tag:
                self.stack.pop()
            self.stack.pop()
        elif tag not in _VOID:
            self.stray.append(tag)


class MarkupValidator:
    """Tag-balance check for HTML/XML. Lenient: HTML may be PLAUSIBLE with notes, INVALID only without tags."""
    languages = frozenset({L.HTML, L.XML})

    def validate(self, source: str) -> ValidationResult:
        if len(source) > MAX_VALIDATE_CHARS:
            return ValidationResult(S.NOT_CHECKED, "source too large to validate", validator="markup")
        parser = _TagCollector()
        try:
            parser.feed(source)
            parser.close()
        except Exception as exc:  # HTMLParser is lenient, but never let a validator raise
            return ValidationResult(S.INVALID, f"markup could not be parsed ({type(exc).__name__})", validator="markup")
        if parser.tags == 0:
            return ValidationResult(S.INVALID, "no markup tags found", validator="markup")
        open_tags = [t for t in parser.stack if t not in _OPTIONAL_CLOSE]
        notes = []
        if open_tags:
            notes.append(f"{len(open_tags)} unclosed element(s)")
        if parser.stray:
            notes.append(f"{len(parser.stray)} stray closing tag(s)")
        return ValidationResult(S.PLAUSIBLE, "; ".join(notes) or "tags look balanced (heuristic check only)",
                                validator="markup")


class ValidatorRegistry:
    """Maps languages to validators. Register a stronger validator to replace a heuristic one."""

    def __init__(self, validators: Iterable[SyntaxValidator] = ()) -> None:
        self._by_language: dict[L, SyntaxValidator] = {}
        for validator in validators:
            self.register(validator)

    def register(self, validator: SyntaxValidator) -> None:
        for language in validator.languages:
            self._by_language[language] = validator

    def get(self, language: L) -> SyntaxValidator | None:
        return self._by_language.get(language)

    def validate(self, language: L, source: str) -> ValidationResult:
        validator = self._by_language.get(language)
        if validator is None:
            return ValidationResult(S.NOT_CHECKED, "no validator for this language")
        try:
            result = validator.validate(source)
        except Exception as exc:  # a faulty plug-in validator must not break analysis
            return ValidationResult(S.NOT_CHECKED, f"validator failed ({type(exc).__name__})")
        return result if isinstance(result, ValidationResult) else ValidationResult(S.NOT_CHECKED, "bad validator result")


def default_registry() -> ValidatorRegistry:
    registry = ValidatorRegistry([PythonSyntaxValidator(), JsonSyntaxValidator(), MarkupValidator()])
    for language in _SYNTAX:
        registry.register(BracketBalanceValidator(language))
    return registry

