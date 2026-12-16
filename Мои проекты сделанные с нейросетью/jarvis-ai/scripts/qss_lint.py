#!/usr/bin/env python3
"""Статическая проверка Qt-стилей (QSS), собираемых из строк Python.

Находит типичную ошибку «лишние/недостающие фигурные скобки»: часть таблицы стилей написана как f-строка
(``{{ ... }}`` → ``{ ... }``), а соседняя часть — обычной строкой, и ``}}`` остаётся в QSS как есть.

Как работает: каждый строковый литерал/f-строка/конкатенация в ``src/`` разбирается через ``ast``; значения
подстановок заменяются нейтральной заглушкой, и получившийся QSS проверяется: скобки сбалансированы,
нет вложенных блоков и удвоенных ``{{``/``}}``. Проверяются только строки, похожие на QSS
(есть ``{``/``}`` и пара ``свойство: значение;``).

Использование: ``python scripts/qss_lint.py [путь ...]`` (по умолчанию ``src``). Код выхода 1 при находках.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

_QSS_HINT = re.compile(r"[\w#.:>\- ]+\{[^{}]*:[^{}]*;?[^{}]*\}?|[a-z-]+\s*:\s*[^;{}]+;", re.I)


def _render(node: ast.AST) -> str | None:
    """Строка с заглушкой ``0`` вместо подстановок; None — если узел не строковый."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out = []
        for part in node.values:
            if isinstance(part, ast.Constant):
                out.append(str(part.value))
            else:
                out.append("0")
        return "".join(out)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _render(node.left), _render(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def problems_in(text: str) -> list[str]:
    """Список проблем в одном QSS-фрагменте (пусто — всё хорошо)."""
    if "{" not in text and "}" not in text:
        return []
    if not _QSS_HINT.search(text) or ";" not in text:
        return []
    found: list[str] = []
    depth = 0
    for ch in text:
        if ch == "{":
            depth += 1
            if depth > 1:
                found.append("вложенный блок '{' внутри QSS-правила")
                break
        elif ch == "}":
            depth -= 1
            if depth < 0:
                found.append("лишняя закрывающая '}'")
                break
    else:
        if depth != 0:
            found.append("не закрыта '{'")
    if "{{" in text or "}}" in text:
        found.append("удвоенные скобки '{{'/'}}' (часть строки не f-строка?)")
    return found


def lint_source(source: str, filename: str = "<string>", all_strings: bool = False) -> list[tuple[str, int, str]]:
    """``all_strings=False``: только аргументы ``setStyleSheet(...)``; True: любые строки файла (каталог ``ui/``)."""
    try:
        tree = ast.parse(source, filename)
    except SyntaxError as exc:
        return [(filename, exc.lineno or 0, f"SyntaxError: {exc.msg}")]
    results: list[tuple[str, int, str]] = []
    covered: set[int] = set()
    allowed: set[int] = set()
    if not all_strings:
        for call in ast.walk(tree):
            if isinstance(call, ast.Call) and getattr(call.func, "attr", "") == "setStyleSheet":
                for arg in call.args:
                    allowed.update(id(n) for n in ast.walk(arg))
    # внешние выражения первыми: BinOp-цепочки и склеенные литералы проверяются целиком, внутренние пропускаются
    nodes = sorted((n for n in ast.walk(tree) if isinstance(n, (ast.Constant, ast.JoinedStr, ast.BinOp))),
                   key=lambda n: (getattr(n, "lineno", 0), -(getattr(n, "end_lineno", 0) or 0)))
    for node in nodes:
        if id(node) in covered or (not all_strings and id(node) not in allowed):
            continue
        text = _render(node)
        if text is None:
            continue
        for child in ast.walk(node):
            covered.add(id(child))
        for problem in problems_in(text):
            results.append((filename, getattr(node, "lineno", 0), problem))
    return results


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv] or [Path("src")]
    files = [p for r in roots for p in ([r] if r.is_file() else sorted(r.rglob("*.py")))]
    total = 0
    for path in files:
        for fname, line, msg in lint_source(path.read_text(encoding="utf-8"), str(path),
                                              all_strings="ui" in path.parts):
            print(f"{fname}:{line}: {msg}")
            total += 1
    print(f"qss_lint: checked {len(files)} files, {total} problem(s)")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
