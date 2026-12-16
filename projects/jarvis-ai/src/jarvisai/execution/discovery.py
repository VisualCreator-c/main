"""Safe executable discovery and probing.

Rules: absolute paths only; the current directory and relative/empty PATH entries are never searched
(Windows would otherwise run ``node.exe`` planted in the working directory); on Windows only ``.exe``
is accepted (``.bat``/``.cmd`` would need a shell); a candidate counts only after it has been run once
with a fixed ``--version`` style argument list and produced the expected output. Nothing is installed.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

from .process import IS_WINDOWS, build_child_env, run_controlled

PROBE_TIMEOUT_S = 10.0
_NODE_VERSION = re.compile(r"^v(\d+)\.(\d+)\.(\d+)")
MIN_NODE = (16, 0, 0)
MIN_PYTHON = (3, 11)


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    path: str = ""
    version: str = ""
    detail: str = ""


def _is_exec_file(path: Path) -> bool:
    try:
        if not path.is_file():
            return False
    except OSError:
        return False
    return path.suffix.lower() == ".exe" if IS_WINDOWS else os.access(path, os.X_OK)


def find_executables(names: Iterable[str], extra_dirs: Iterable[str | Path] = (), *,
                     path_env: str | None = None) -> list[Path]:
    """Candidates in search order. Relative, empty and non-directory PATH entries are skipped."""
    dirs: list[Path] = []
    raw = os.environ.get("PATH", "") if path_env is None else path_env
    for entry in [*raw.split(os.pathsep), *[str(d) for d in extra_dirs]]:
        entry = entry.strip().strip('"')
        if not entry or not os.path.isabs(entry):
            continue
        p = Path(entry)
        if p not in dirs and p.is_dir():
            dirs.append(p)
    found: list[Path] = []
    for d in dirs:
        for name in names:
            candidate = d / (name + ".exe" if IS_WINDOWS and not name.lower().endswith(".exe") else name)
            if _is_exec_file(candidate) and candidate not in found:
                found.append(candidate)
    return found


def check_explicit_path(path: str | Path | None, allowed_names: Iterable[str]) -> tuple[Path | None, str]:
    """Validate a user-configured path BEFORE it is ever executed."""
    if path is None or not str(path).strip():
        return None, "empty executable path"
    raw = str(path)
    if "\x00" in raw or any(part == ".." for part in Path(raw).parts):
        return None, "executable path contains forbidden components"
    p = Path(raw)
    if not p.is_absolute():
        return None, "executable path must be absolute"
    if not p.exists():
        return None, f"file not found: {p.name}"
    if p.is_dir() or not _is_exec_file(p):
        return None, f"not an executable file: {p.name}"
    stem = p.name.lower()
    if IS_WINDOWS and stem.endswith(".exe"):
        stem = stem[:-4]
    if not any(re.fullmatch(pattern, stem) for pattern in allowed_names):
        return None, f"unexpected executable name: {p.name}"
    return p, ""


def _probe_env(workdir: Path) -> dict[str, str]:
    return build_child_env(workdir)


def _run_probe(argv: list[str], workdir: Path) -> tuple[int | None, str, str, str]:
    workdir.mkdir(parents=True, exist_ok=True)
    out = run_controlled(argv, cwd=workdir, env=_probe_env(workdir), timeout_s=PROBE_TIMEOUT_S, output_limit=4000)
    return out.exit_code, out.stdout, out.stderr, out.spawn_error


_cache_lock = threading.Lock()
_probe_cache: dict[tuple, ProbeResult] = {}


def _signature(path: Path) -> tuple:
    try:
        st = path.stat()
        return (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(path), 0, 0)


def probe_node(path: Path, workdir: Path) -> ProbeResult:
    key = ("node", _signature(path))
    with _cache_lock:
        if key in _probe_cache:
            return _probe_cache[key]
    code, stdout, stderr, spawn_error = _run_probe([str(path), "--version"], workdir)
    if spawn_error:
        result = ProbeResult(False, str(path), detail=f"cannot start: {spawn_error}")
    else:
        m = _NODE_VERSION.match(stdout.strip())
        if code != 0 or not m:
            result = ProbeResult(False, str(path), detail="not Node.js (unexpected --version output)")
        else:
            ver = tuple(int(x) for x in m.groups())
            result = (ProbeResult(True, str(path), stdout.strip().lstrip("v")) if ver >= MIN_NODE else
                      ProbeResult(False, str(path), stdout.strip().lstrip("v"),
                                  f"Node.js {ver[0]} is too old (need >= {MIN_NODE[0]})"))
    with _cache_lock:
        _probe_cache[key] = result
    return result


def probe_python(path: Path, workdir: Path) -> ProbeResult:
    key = ("python", _signature(path))
    with _cache_lock:
        if key in _probe_cache:
            return _probe_cache[key]
    script = "import sys;print('%d.%d.%d' % sys.version_info[:3]);print(sys.implementation.name)"
    code, stdout, stderr, spawn_error = _run_probe([str(path), "-I", "-S", "-c", script], workdir)
    lines = stdout.split()
    if spawn_error:
        result = ProbeResult(False, str(path), detail=f"cannot start: {spawn_error}")
    elif code != 0 or len(lines) != 2 or not re.fullmatch(r"\d+\.\d+\.\d+", lines[0]):
        result = ProbeResult(False, str(path), detail="not a Python interpreter (unexpected output)")
    elif lines[1] != "cpython":
        result = ProbeResult(False, str(path), lines[0], f"unsupported implementation: {lines[1]}")
    else:
        ver = tuple(int(x) for x in lines[0].split("."))
        result = (ProbeResult(True, str(path), lines[0]) if ver[:2] >= MIN_PYTHON else
                  ProbeResult(False, str(path), lines[0], f"Python {lines[0]} is too old (need >= 3.11)"))
    with _cache_lock:
        _probe_cache[key] = result
    return result


def clear_probe_cache() -> None:
    with _cache_lock:
        _probe_cache.clear()


def windows_python_dirs(host_env: Mapping[str, str] | None = None) -> list[Path]:
    env = os.environ if host_env is None else host_env
    out: list[Path] = []
    for base in (env.get("LOCALAPPDATA"), env.get("ProgramFiles"), env.get("ProgramW6432")):
        if base and os.path.isabs(base):
            root = Path(base) / ("Programs/Python" if base == env.get("LOCALAPPDATA") else "")
            try:
                out.extend(sorted(root.glob("Python3*"), reverse=True))
            except OSError:
                pass
    return out


def is_windows_store_stub(path: Path) -> bool:
    """The ``WindowsApps\\python.exe`` alias opens the Store instead of running Python."""
    return IS_WINDOWS and "windowsapps" in str(path).lower()
