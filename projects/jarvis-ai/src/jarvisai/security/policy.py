"""Политика безопасности: каналы подтверждения и проверка путей.

Принципы:
* никакого выполнения произвольных команд оболочки — только типизированные инструменты;
* STRICT-действия подтверждаются только кнопкой в UI (чтобы голос из ТВ/видео не мог
  выключить компьютер);
* удаление — только в корзину (реализуется в инструменте файловой системы), системные
  каталоги для изменения закрыты полностью.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Iterable

from jarvisai.core.types import Risk


class Channel(str, Enum):
    VOICE = "voice"
    UI = "ui"


def channel_accepted(risk: Risk, channel: Channel) -> bool:
    """Может ли подтверждение, пришедшее по каналу, разрешить действие данного риска."""
    if risk == Risk.SAFE:
        return True
    if risk == Risk.CONFIRM:
        return True  # и голос, и UI
    return channel == Channel.UI  # STRICT


class Operation(str, Enum):
    READ = "read"
    CREATE = "create"
    MODIFY = "modify"
    DELETE = "delete"


@dataclass(frozen=True)
class PathVerdict:
    allowed: bool
    risk: Risk
    reason: str = ""


def default_protected_dirs() -> list[Path]:
    """Системные каталоги Windows, в которых ассистент ничего не меняет."""
    names = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData")
    return [Path(os.environ[n]) for n in names if os.environ.get(n)]


def _norm(p: Path) -> str:
    return os.path.normcase(os.path.abspath(os.path.realpath(p)))


def _is_inside(path: str, root: str) -> bool:
    root = root.rstrip(os.sep) + os.sep
    return (path + os.sep).startswith(root)


class PathPolicy:
    """Классифицирует операцию над путём по риску."""

    def __init__(self, protected: Iterable[Path] | None = None,
                 user_roots: Iterable[Path] | None = None) -> None:
        prot = default_protected_dirs() if protected is None else list(protected)
        self._protected = [_norm(p) for p in prot]
        roots = [Path.home()] if user_roots is None else list(user_roots)
        self._user_roots = [_norm(p) for p in roots]

    def classify(self, path: str | os.PathLike[str], op: Operation) -> PathVerdict:
        p = _norm(Path(path))
        if any(_is_inside(p, r) or p == r for r in self._protected):
            if op == Operation.READ:
                return PathVerdict(True, Risk.SAFE)
            return PathVerdict(False, Risk.STRICT, "protected system location")
        in_user = any(_is_inside(p, r) or p == r for r in self._user_roots)
        if op in (Operation.READ, Operation.CREATE) and in_user:
            return PathVerdict(True, Risk.SAFE)
        if op == Operation.READ:
            return PathVerdict(True, Risk.SAFE)
        # создание вне домашнего каталога, любое изменение и удаление
        return PathVerdict(True, Risk.CONFIRM, "needs confirmation")
