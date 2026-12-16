"""Per-execution workspaces and safe source-file creation."""
from __future__ import annotations

import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Iterable

_ALLOWED_SOURCE_NAMES = frozenset({"main.js", "check.js", "main.py"})
_BAD_CHARS = (",", "*", "\x00", "?", '"', "<", ">", "|")


class WorkspaceError(Exception):
    pass


def validate_base(base: str | Path, forbidden_roots: Iterable[str | Path] = ()) -> Path:
    """Return the resolved base directory, creating it if needed, or raise WorkspaceError.

    Rejected: relative paths, ``..`` components, odd characters, a symlinked base, filesystem roots,
    and anything that equals, contains or lies inside a forbidden root (chat history, licensing data...).
    """
    raw = str(base)
    if any(ch in raw for ch in _BAD_CHARS):
        raise WorkspaceError("workspace path contains forbidden characters")
    p = Path(raw)
    if not p.is_absolute():
        raise WorkspaceError("workspace must be an absolute path")
    if any(part == ".." for part in p.parts):
        raise WorkspaceError("workspace path must not contain '..'")
    if p.parent == p:
        raise WorkspaceError("a filesystem root cannot be used as a workspace")
    if p.is_symlink():
        raise WorkspaceError("workspace must not be a symbolic link")
    try:
        p.mkdir(parents=True, exist_ok=True)
        resolved = p.resolve(strict=True)
    except OSError as exc:
        raise WorkspaceError(f"workspace cannot be created: {exc}") from exc
    if resolved.parent == resolved:
        raise WorkspaceError("a filesystem root cannot be used as a workspace")
    try:
        home = Path.home().resolve()
    except (RuntimeError, OSError):
        home = None
    if home is not None and resolved == home:
        raise WorkspaceError("the home directory itself cannot be used as a workspace")
    for root in forbidden_roots:
        try:
            r = Path(root).resolve()
        except OSError:
            continue
        if resolved == r or r in resolved.parents or resolved in r.parents:
            raise WorkspaceError("workspace overlaps a protected application directory")
    return resolved


def create_run_dir(base: Path) -> Path:
    """Unique, exclusive, owner-only directory ``base/run-<uuid>`` with a ``tmp`` sub-directory."""
    for _ in range(5):
        run = base / f"run-{uuid.uuid4().hex}"
        try:
            run.mkdir(mode=0o700)
        except FileExistsError:
            continue
        except OSError as exc:
            raise WorkspaceError(f"cannot create run directory: {exc}") from exc
        resolved = run.resolve(strict=True)
        if resolved.parent != base:
            shutil.rmtree(run, ignore_errors=True)
            raise WorkspaceError("run directory escaped the workspace")
        (resolved / "tmp").mkdir(mode=0o700)
        return resolved
    raise WorkspaceError("could not allocate a unique run directory")


def write_source(run_dir: Path, name: str, code: str) -> Path:
    """Create the source file exclusively (never overwrites, never follows a pre-existing link).

    ``name`` is chosen by the engine from a fixed set; user data never influences the file name."""
    if name not in _ALLOWED_SOURCE_NAMES:
        raise WorkspaceError("unexpected source file name")
    target = run_dir / name
    if target.resolve().parent != run_dir.resolve():
        raise WorkspaceError("source path escapes the run directory")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags, 0o600)
    except OSError as exc:
        raise WorkspaceError(f"cannot create source file: {exc}") from exc
    with os.fdopen(fd, "wb") as handle:
        handle.write(code.encode("utf-8"))   # UTF-8 without BOM, exact bytes
    return target


def cleanup_run_dir(run_dir: Path, base: Path, *, attempts: int = 5) -> bool:
    """Remove the run directory (only if it really is ``base/run-*``). True when it is gone."""
    try:
        if run_dir.parent != base or not run_dir.name.startswith("run-"):
            return False
    except OSError:
        return False
    for attempt in range(attempts):
        shutil.rmtree(run_dir, ignore_errors=True)
        if not run_dir.exists():
            return True
        time.sleep(0.05 * (attempt + 1))   # Windows may keep a handle for a moment after exit
    return not run_dir.exists()
