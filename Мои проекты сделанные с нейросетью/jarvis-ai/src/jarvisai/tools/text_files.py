"""Bounded local text operations within the home or configured working directory."""
from __future__ import annotations

import os
from pathlib import Path
import stat

from jarvisai.core.types import ToolResult
from jarvisai.fileops.safe import FileOpError, destination_policy, safe_member_parts
from jarvisai.security.policy import Operation, PathPolicy

MAX_BYTES = 1024 * 1024
PREVIEW_LIMIT = 2000
TEXT_EXTENSIONS = frozenset({
    ".txt", ".md", ".json", ".csv", ".log", ".py", ".js", ".html", ".css",
    ".xml", ".yaml", ".yml", ".ini", ".toml", ".tsv", ".rst",
})


def _target(value: str, roots: tuple[Path, ...], policy: PathPolicy) -> Path:
    path = Path(value)
    if (not path.is_absolute() or ".." in path.parts or path.suffix.casefold() not in TEXT_EXTENSIONS
            or str(path).startswith(("\\\\", "//")) or any(":" in part for part in path.parts[1:])):
        raise ValueError("file_path_invalid")
    if os.name == "nt":
        try:
            safe_member_parts("/".join(path.parts[1:]))
        except FileOpError:
            raise ValueError("file_path_invalid") from None
        if destination_policy(str(path.parent)).verdict == "deny":
            raise PermissionError
    for entry in (*path.parents, path):
        try:
            info = entry.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400):
            raise PermissionError
    resolved = path.resolve()
    if (not any(resolved.is_relative_to(root.resolve()) for root in roots)
            or not policy.classify(resolved, Operation.CREATE).allowed):
        raise PermissionError
    return resolved


def _decode(blob: bytes) -> str:
    try:
        value = blob.decode("utf-8-sig")
    except UnicodeDecodeError:
        value = blob.decode("cp1251")
    if any((ord(char) < 32 and char not in "\t\r\n") or 127 <= ord(char) < 160 for char in value):
        raise ValueError("file_not_text")
    return value


def read_file(path: str, roots: tuple[Path, ...], policy: PathPolicy) -> ToolResult:
    try:
        target = _target(path, roots, policy)
        info = target.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            return ToolResult.failure("file_path_denied")
        if not stat.S_ISREG(info.st_mode):
            return ToolResult.failure("file_not_text")
        if info.st_size > MAX_BYTES:
            return ToolResult.failure("file_too_large")
        with target.open("rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return ToolResult.failure("file_path_denied")
            blob = stream.read(MAX_BYTES + 1)
        if len(blob) > MAX_BYTES:
            return ToolResult.failure("file_too_large")
        text = _decode(blob)
    except (ValueError, UnicodeError) as exc:
        return ToolResult.failure(str(exc) if str(exc) in {"file_path_invalid", "file_not_text"} else "file_not_text")
    except FileNotFoundError:
        return ToolResult.failure("file_missing")
    except PermissionError:
        return ToolResult.failure("file_path_denied")
    except OSError:
        return ToolResult.failure("file_io")
    return ToolResult.success("file_text_read", chars=len(text), private_preview=text[:PREVIEW_LIMIT])


def write_file(path: str, content: str, roots: tuple[Path, ...], policy: PathPolicy) -> ToolResult:
    created = None
    verified = False
    try:
        target = _target(path, roots, policy)
        blob = content.encode("utf-8")
        if len(blob) > MAX_BYTES:
            return ToolResult.failure("file_too_large")
        _decode(blob)
        with target.open("xb+") as stream:
            created = os.fstat(stream.fileno())
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
            stream.seek(0)
            if stream.read(MAX_BYTES + 1) != blob or not os.path.samestat(created, target.lstat()):
                raise OSError
        verified = True
    except FileExistsError:
        return ToolResult.failure("file_exists")
    except (ValueError, UnicodeError) as exc:
        return ToolResult.failure("file_path_invalid" if str(exc) == "file_path_invalid" else "file_not_text")
    except PermissionError:
        return ToolResult.failure("file_path_denied")
    except OSError:
        return ToolResult.failure("file_io")
    finally:
        if created is not None and not verified:
            try:
                if os.path.samestat(created, target.lstat()):
                    target.unlink()
            except OSError:
                pass
    return ToolResult.success("file_text_written", chars=len(content))
