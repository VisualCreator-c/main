"""Deterministic Windows absolute-path commands. Never reinterpret path tokens as websites/apps.

This module only parses; a separate typed tool checks the real file, platform,
permissions, and receives confirmation before executing scripts.
"""
from __future__ import annotations

from dataclasses import dataclass
import ntpath
import re

_LEAD = re.compile(
    r"^(?P<verb>открой|открыть|запусти|запустить|выполни|open|launch|start|run)\s+"
    r"(?:(?:файл|файлик|file)\s+)?(?:(?:по\s+пути|at\s+path)\s+)?(?P<target>.+)$", re.I | re.S,
)
_DRIVE = re.compile(r"^[a-zA-Z]:[\\/]")
_UNC = re.compile(r"^\\\\(?![?.]\\)[^\\/]+[\\/][^\\/]+[\\/].+")
_FORBIDDEN = re.compile(r"[\x00-\x1f]")
_RUN = frozenset({"запусти", "запустить", "выполни", "launch", "start", "run"})


@dataclass(frozen=True)
class PathCommand:
    path: str
    mode: str                     # open | run


def absolute_windows_path(value: str) -> bool:
    """Accept only explicit drive-rooted and UNC file paths; never relative commands."""
    if not isinstance(value, str) or len(value) > 4096 or _FORBIDDEN.search(value):
        return False
    if value.startswith(("\\\\?\\", "\\\\.\\")):
        return False
    return bool(_DRIVE.match(value) or _UNC.match(value)) and ntpath.isabs(value)


def parse_path_command(text: str) -> PathCommand | None:
    match = _LEAD.fullmatch(str(text or "").strip())
    if not match:
        return None
    value = match["target"].strip()
    # Windows paths can contain spaces/Cyrillic; strip only one pair of surrounding quotes.
    if len(value) >= 2 and (value[0], value[-1]) in {('"', '"'), ("'", "'"), ('«', '»'), ('“', '”')}:
        value = value[1:-1]
    if not absolute_windows_path(value):
        return None
    return PathCommand(value, "run" if match["verb"].casefold() in _RUN else "open")
