"""Static language tables: fence-label aliases, file extensions, runtime requirements.

A runtime name here only says what WOULD be needed. Stage 6.4A never probes for installed
interpreters and never claims a recognised language is executable.
"""
from __future__ import annotations

import re

from .models import CodeLanguage as L

FENCE_ALIASES: dict[str, L] = {
    "python": L.PYTHON, "py": L.PYTHON, "python3": L.PYTHON, "py3": L.PYTHON, "pycon": L.PYTHON,
    "javascript": L.JAVASCRIPT, "js": L.JAVASCRIPT, "node": L.JAVASCRIPT, "nodejs": L.JAVASCRIPT,
    "jsx": L.JAVASCRIPT, "mjs": L.JAVASCRIPT, "cjs": L.JAVASCRIPT,
    "typescript": L.TYPESCRIPT, "ts": L.TYPESCRIPT, "tsx": L.TYPESCRIPT,
    "powershell": L.POWERSHELL, "ps1": L.POWERSHELL, "pwsh": L.POWERSHELL, "ps": L.POWERSHELL,
    "bash": L.BASH, "sh": L.BASH, "shell": L.BASH, "zsh": L.BASH, "console": L.BASH, "shellscript": L.BASH,
    "bat": L.BATCH, "batch": L.BATCH, "cmd": L.BATCH,
    "c": L.C, "h": L.C,
    "cpp": L.CPP, "c++": L.CPP, "cc": L.CPP, "cxx": L.CPP, "hpp": L.CPP, "hxx": L.CPP,
    "csharp": L.CSHARP, "cs": L.CSHARP, "c#": L.CSHARP,
    "java": L.JAVA, "go": L.GO, "golang": L.GO, "rust": L.RUST, "rs": L.RUST,
    "php": L.PHP, "ruby": L.RUBY, "rb": L.RUBY,
    "html": L.HTML, "htm": L.HTML, "xhtml": L.HTML,
    "css": L.CSS, "json": L.JSON, "jsonc": L.JSON, "json5": L.JSON,
    "sql": L.SQL, "mysql": L.SQL, "postgresql": L.SQL, "postgres": L.SQL, "sqlite": L.SQL, "tsql": L.SQL,
    "plsql": L.SQL, "xml": L.XML, "yaml": L.YAML, "yml": L.YAML,
}
# Languages we can name from an explicit label/extension only (CodeLanguage.OTHER).
OTHER_LABELS = frozenset({
    "kotlin", "swift", "lua", "perl", "r", "dart", "scala", "haskell", "matlab", "objectivec", "objc",
    "toml", "ini", "dockerfile", "makefile", "groovy", "elixir", "erlang", "clojure", "julia", "fortran",
    "cobol", "pascal", "vb", "vbnet", "vba", "assembly", "asm", "nasm", "scss", "sass", "less", "graphql",
    "kt", "swiftui", "ps", "tcl", "zig", "nim", "ocaml", "fsharp", "lisp", "scheme", "prolog", "solidity",
})
# Labels that mean "not source code" (sample output, plain text, diffs...).
OUTPUT_LABELS = frozenset({"text", "txt", "plain", "plaintext", "output", "out", "log", "logs", "stdout",
                           "stderr", "traceback", "csv", "tsv", "markdown", "md", "diff", "patch", "none"})

EXTENSIONS: dict[str, L] = {
    ".py": L.PYTHON, ".pyw": L.PYTHON, ".js": L.JAVASCRIPT, ".mjs": L.JAVASCRIPT, ".cjs": L.JAVASCRIPT,
    ".jsx": L.JAVASCRIPT, ".ts": L.TYPESCRIPT, ".tsx": L.TYPESCRIPT, ".ps1": L.POWERSHELL,
    ".psm1": L.POWERSHELL, ".sh": L.BASH, ".bash": L.BASH, ".zsh": L.BASH, ".bat": L.BATCH, ".cmd": L.BATCH,
    ".c": L.C, ".h": L.C, ".cpp": L.CPP, ".cc": L.CPP, ".cxx": L.CPP, ".hpp": L.CPP, ".hh": L.CPP,
    ".cs": L.CSHARP, ".java": L.JAVA, ".go": L.GO, ".rs": L.RUST, ".php": L.PHP, ".rb": L.RUBY,
    ".html": L.HTML, ".htm": L.HTML, ".css": L.CSS, ".json": L.JSON, ".sql": L.SQL, ".xml": L.XML,
    ".yaml": L.YAML, ".yml": L.YAML,
}
OTHER_EXTENSIONS: dict[str, str] = {
    ".kt": "kotlin", ".swift": "swift", ".lua": "lua", ".pl": "perl", ".r": "r", ".dart": "dart",
    ".scala": "scala", ".hs": "haskell", ".m": "matlab", ".toml": "toml", ".ini": "ini",
    ".scss": "scss", ".vb": "vb", ".asm": "assembly", ".jl": "julia", ".ex": "elixir",
}

DISPLAY_NAMES: dict[L, str] = {
    L.PYTHON: "Python", L.JAVASCRIPT: "JavaScript", L.TYPESCRIPT: "TypeScript", L.POWERSHELL: "PowerShell",
    L.BASH: "Bash", L.BATCH: "Batch", L.C: "C", L.CPP: "C++", L.CSHARP: "C#", L.JAVA: "Java", L.GO: "Go",
    L.RUST: "Rust", L.PHP: "PHP", L.RUBY: "Ruby", L.HTML: "HTML", L.CSS: "CSS", L.JSON: "JSON",
    L.SQL: "SQL", L.XML: "XML", L.YAML: "YAML", L.OTHER: "other", L.UNKNOWN: "unknown",
}

# Runtime that WOULD be needed to run the language. None => nothing to run (data/markup).
# HTML/CSS/JSON/XML/YAML are recognised but have no interpreter in this sense.
RUNTIME: dict[L, str | None] = {
    L.PYTHON: "python", L.JAVASCRIPT: "node", L.TYPESCRIPT: "node+tsc", L.POWERSHELL: "powershell",
    L.BASH: "bash", L.BATCH: "cmd", L.C: "c-compiler", L.CPP: "c++-compiler", L.CSHARP: "dotnet",
    L.JAVA: "jdk", L.GO: "go", L.RUST: "rustc", L.PHP: "php", L.RUBY: "ruby", L.SQL: "sql-engine",
    L.HTML: None, L.CSS: None, L.JSON: None, L.XML: None, L.YAML: None, L.OTHER: None, L.UNKNOWN: None,
}

# Prose mentions of a language ("fix this JavaScript program"), RU + EN.
MENTION_PATTERNS: tuple[tuple[L, str], ...] = (
    (L.TYPESCRIPT, r"typescript|тайпскрипт"),
    (L.JAVASCRIPT, r"javascript|java\s*script|джава\s*скрипт|\bjs\b|\bnode\.?js\b"),
    (L.POWERSHELL, r"powershell|power\s*shell|пауэр\s*шелл|павер\s*шелл"),
    (L.PYTHON, r"python|питон|пайтон"),
    (L.CSHARP, r"c#|c\s*sharp|си\s*шарп"),
    (L.CPP, r"c\+\+|\bcpp\b|си\s*плюс\s*плюс"),
    (L.JAVA, r"\bjava\b|\bджава\b"),
    (L.BASH, r"\bbash\b|\bбаш\b|shell\s+script|шелл"),
    (L.HTML, r"\bhtml\b"), (L.CSS, r"\bcss\b"), (L.JSON, r"\bjson\b"), (L.SQL, r"\bsql\b"),
    (L.GO, r"\bgolang\b|\bgo\s+(?:program|code|script)\b"), (L.RUST, r"\brust\b"),
    (L.PHP, r"\bphp\b"), (L.RUBY, r"\bruby\b"),
    (L.C, r"(?<![\w+#])c(?:\s+(?:program|code|language|programme)|-код|\s+код)\b|на\s+си\b|\bsi\b"),
)
_MENTION_RES = tuple((lang, re.compile(p, re.IGNORECASE)) for lang, p in MENTION_PATTERNS)


def mentioned_language(prose: str) -> L | None:
    """Language named in prose, if exactly one distinct language is named; else None."""
    found: list[L] = []
    for lang, rx in _MENTION_RES:
        if rx.search(prose) and lang not in found:
            found.append(lang)
    # "TypeScript" also matches the JavaScript pattern only via \bjs\b, which it does not; but
    # "Node.js and JavaScript" is one language.
    return found[0] if len(found) == 1 else None


def alias_to_language(label: str) -> tuple[L, str] | None:
    """Map a fence label to (language, other_label). None if the label is not a language."""
    key = label.strip().lower().lstrip(".")
    if key in FENCE_ALIASES:
        return FENCE_ALIASES[key], ""
    if key in OTHER_LABELS:
        return L.OTHER, key
    return None


def extension_to_language(filename: str) -> tuple[L, str] | None:
    name = filename.strip().lower()
    dot = name.rfind(".")
    if dot < 0:
        base = name
        if base in {"dockerfile", "makefile"}:
            return L.OTHER, base
        return None
    ext = name[dot:]
    if ext in EXTENSIONS:
        return EXTENSIONS[ext], ""
    if ext in OTHER_EXTENSIONS:
        return L.OTHER, OTHER_EXTENSIONS[ext]
    return None


def runtime_for(language: L) -> str | None:
    return RUNTIME.get(language)
