"""Dependency hints between code blocks and execution-order resolution (no execution)."""
from __future__ import annotations

import re
from typing import Sequence

from .models import BlockRole, CodeBlock, CodeLanguage as L

_PY_DEF = re.compile(r"^[ \t]*(?:async[ \t]+)?(?:def|class)[ \t]+(\w+)", re.MULTILINE)
_JS_DEF = re.compile(r"^[ \t]*(?:export[ \t]+)?(?:async[ \t]+)?(?:function[ \t]*\*?[ \t]*(\w+)|class[ \t]+(\w+)|"
                     r"(?:const|let|var)[ \t]+(\w+)[ \t]*=[ \t]*(?:async[ \t]*)?(?:function|\())", re.MULTILINE)
_SQL_TABLE_DDL = re.compile(r"\bCREATE[ \t]+TABLE[ \t]+(?:IF[ \t]+NOT[ \t]+EXISTS[ \t]+)?[`\"]?(\w+)", re.IGNORECASE)
_SQL_TABLE_USE = re.compile(r"\b(?:FROM|INTO|UPDATE|JOIN)[ \t]+[`\"]?(\w+)", re.IGNORECASE)
_DOM = re.compile(r"\b(?:document\.|getElementById|querySelector|addEventListener)")
_FAMILIES = ({L.PYTHON}, {L.JAVASCRIPT, L.TYPESCRIPT}, {L.JAVA}, {L.CSHARP}, {L.PHP}, {L.RUBY}, {L.GO}, {L.RUST})


def _defined(block: CodeBlock) -> set[str]:
    if block.language is L.PYTHON:
        return {n for n in _PY_DEF.findall(block.source) if len(n) >= 3}
    if block.language in (L.JAVASCRIPT, L.TYPESCRIPT):
        return {n for groups in _JS_DEF.findall(block.source) for n in groups if n and len(n) >= 3}
    return set()


def _same_family(a: L, b: L) -> bool:
    return any(a in fam and b in fam for fam in _FAMILIES)


def find_dependencies(blocks: Sequence[CodeBlock]) -> dict[int, tuple[int, ...]]:
    """Map block index -> indices of blocks it appears to depend on (heuristic, order-insensitive)."""
    code = [b for b in blocks if b.role is BlockRole.CODE and not b.inline]
    deps: dict[int, set[int]] = {b.index: set() for b in blocks}
    for b in code:
        for other in code:
            if other.index == b.index:
                continue
            if other.filename:
                stem = re.escape(other.filename)
                if re.search(r"(?<![\w.])" + stem + r"(?![\w])", b.source) or \
                        re.search(r"(?<![\w.])" + re.escape(other.filename.rsplit(".", 1)[0]) + r"(?=[\"'])", b.source):
                    deps[b.index].add(other.index)
                    continue
                module = other.filename.rsplit(".", 1)[0].rsplit("/", 1)[-1]
                if b.language is L.PYTHON and other.language is L.PYTHON and re.search(
                        rf"^[ \t]*(?:from[ \t]+{re.escape(module)}[ \t]+import|import[ \t]+{re.escape(module)}\b)",
                        b.source, re.MULTILINE):
                    deps[b.index].add(other.index)
                    continue
            if _same_family(b.language, other.language):
                names = _defined(other) - _defined(b)
                if any(re.search(rf"(?<![\w.]){re.escape(n)}[ \t]*\(", b.source) for n in names):
                    deps[b.index].add(other.index)
                    continue
            if b.language in (L.JAVASCRIPT, L.TYPESCRIPT) and other.language is L.HTML and _DOM.search(b.source):
                deps[b.index].add(other.index)
            elif b.language is L.SQL and other.language is L.SQL:
                tables = set(_SQL_TABLE_DDL.findall(other.source))
                used = set(_SQL_TABLE_USE.findall(b.source))
                if tables & {u for u in used} and not _SQL_TABLE_DDL.search(b.source):
                    deps[b.index].add(other.index)
    return {k: tuple(sorted(v)) for k, v in deps.items()}


def resolve_execution_order(runnable: Sequence[int], deps: dict[int, tuple[int, ...]]) -> tuple[tuple[int, ...] | None, bool]:
    """Return (order, ambiguous) for the runnable block indices.

    One runnable block -> that block. Several -> only when exactly one 'entry' block transitively
    depends on all the others (so the order is forced); otherwise the order is ambiguous."""
    run = list(runnable)
    if not run:
        return None, False
    if len(run) == 1:
        return (run[0],), False
    inside = set(run)

    def closure(node: int, seen: set[int]) -> set[int]:
        for d in deps.get(node, ()):
            if d in inside and d not in seen:
                seen.add(d)
                closure(d, seen)
        return seen

    reach = {n: closure(n, set()) for n in run}
    if any(n in reach[n] for n in run):  # cycle
        return None, True
    sinks = [n for n in run if not any(n in reach[m] for m in run if m != n)]
    if len(sinks) != 1 or reach[sinks[0]] != inside - {sinks[0]}:
        return None, True
    entry = sinks[0]
    order = sorted(reach[entry], key=lambda n: len(reach[n])) + [entry]
    return tuple(order), False
