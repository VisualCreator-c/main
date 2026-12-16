"""Runtime backends and the extensible runtime registry.

Python  -> existing ``RestrictedPythonRunner`` (AST guard kept as is).
Node.js -> controlled subprocess, ``node --check`` for validation.
Everything else the 6.4A recogniser knows is registered as recognised-but-not-executable.
"""
from __future__ import annotations

import ast
import re
import sys
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from jarvisai.chat.code_recognition.languages import DISPLAY_NAMES, RUNTIME
from jarvisai.chat.code_recognition.models import CodeLanguage
from jarvisai.chat.code_runner import RestrictedPythonRunner

from . import discovery
from .models import (DEFAULT_OUTPUT_LIMIT, DEFAULT_TIMEOUT_S, ErrorCode, ExecutionRequest, RuntimeInfo,
                     RuntimeStatus, ValidationOutcome)
from .process import IS_WINDOWS, build_child_env, run_controlled
from .workspace import write_source

PYTHON_LIMITATIONS = (
    "Same-user child process; NOT an OS sandbox.",
    "Filesystem: open() is redirected into the per-run workspace by the AST-guarded runner; this is a "
    "language-level restriction, not an OS one.",
    "Network: the AST guard allows only a fixed list of standard modules (no socket/urllib/os/subprocess); "
    "no OS-level network blocking is applied.",
    "POSIX: RLIMIT memory/CPU/file-size/open-files. Windows: Job Object memory cap (UNVERIFIED on real Windows).",
    "Timeout is clamped to 1-15 s by the runner; exit_code is the interpreter's (the runner reports "
    "script exceptions through JSON, so a failing script still exits 0 and is mapped to exit_code 1).",
)


@dataclass
class BackendOutcome:
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    timed_out: bool = False
    cancelled: bool = False
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    error_code: ErrorCode | None = None
    error_message: str = ""
    error_line: int | None = None
    pid: int | None = None


class RuntimeBackend(ABC):
    runtime_id: str
    language: CodeLanguage
    default_timeout_s: float = DEFAULT_TIMEOUT_S
    default_output_limit: int = DEFAULT_OUTPUT_LIMIT

    @abstractmethod
    def discover(self, refresh: bool = False) -> RuntimeInfo: ...

    @abstractmethod
    def validate(self, code: str, runtime: RuntimeInfo, scratch: Path) -> ValidationOutcome: ...

    @abstractmethod
    def build_command(self, runtime: RuntimeInfo, run_dir: Path) -> list[str]: ...

    @abstractmethod
    def execute(self, request: ExecutionRequest, runtime: RuntimeInfo, run_dir: Path,
                cancel_event: threading.Event) -> BackendOutcome: ...


# ---------------------------------------------------------------------------------------------
class UnsupportedBackend(RuntimeBackend):
    """Recognised by 6.4A but intentionally not executable in 6.4B. Never runs anything."""

    def __init__(self, language: CodeLanguage) -> None:
        self.language = language
        self.runtime_id = RUNTIME.get(language) or language.value

    def discover(self, refresh: bool = False) -> RuntimeInfo:
        name = DISPLAY_NAMES.get(self.language, self.language.value)
        if RUNTIME.get(self.language) is None:
            return RuntimeInfo(self.runtime_id, self.language, RuntimeStatus.NOT_EXECUTABLE,
                               detail=f"{name} is markup/data or unidentified: there is nothing to run")
        return RuntimeInfo(self.runtime_id, self.language, RuntimeStatus.EXECUTION_NOT_SUPPORTED,
                           detail=f"{name} is recognised, but execution is not implemented in this stage")

    def validate(self, code, runtime, scratch) -> ValidationOutcome:
        return ValidationOutcome(False, ErrorCode.UNSUPPORTED_LANGUAGE, "language is not executable", validator="none")

    def build_command(self, runtime, run_dir) -> list[str]:
        raise NotImplementedError("unsupported language")

    def execute(self, request, runtime, run_dir, cancel_event) -> BackendOutcome:
        return BackendOutcome(error_code=ErrorCode.UNSUPPORTED_LANGUAGE, error_message="language is not executable")


# ---------------------------------------------------------------------------------------------
class PythonBackend(RuntimeBackend):
    runtime_id = "python"
    language = CodeLanguage.PYTHON

    def __init__(self, configured_path: str | Path | None = None) -> None:
        self._configured = configured_path
        self._info: RuntimeInfo | None = None
        self._lock = threading.Lock()

    def _candidates(self) -> list[Path]:
        out: list[Path] = []
        if not getattr(sys, "frozen", False) and sys.executable:
            out.append(Path(sys.executable))        # frozen builds: sys.executable is the app itself, so skipped
        extra = discovery.windows_python_dirs() if IS_WINDOWS else []
        out.extend(discovery.find_executables(("python3", "python"), extra))
        seen, unique = set(), []
        for c in out:
            if str(c) not in seen and not discovery.is_windows_store_stub(c):
                seen.add(str(c))
                unique.append(c)
        return unique

    def discover(self, refresh: bool = False) -> RuntimeInfo:
        with self._lock:
            if self._info is not None and not refresh:
                return self._info
            self._info = self._discover()
            return self._info

    def _discover(self) -> RuntimeInfo:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="jarvis-probe-") as tmp:
            probe_dir = Path(tmp)
            if self._configured is not None:
                path, why = discovery.check_explicit_path(self._configured, (r"python(\d(\.\d+)?)?",))
                if path is None:
                    return RuntimeInfo("python", CodeLanguage.PYTHON, RuntimeStatus.INVALID, detail=why)
                probe = discovery.probe_python(path, probe_dir)
                if not probe.ok:
                    return RuntimeInfo("python", CodeLanguage.PYTHON, RuntimeStatus.INVALID, str(path),
                                       probe.version or None, probe.detail)
                return RuntimeInfo("python", CodeLanguage.PYTHON, RuntimeStatus.AVAILABLE, str(path), probe.version,
                                   "configured interpreter", True, PYTHON_LIMITATIONS)
            rejected = ""
            for candidate in self._candidates():
                probe = discovery.probe_python(candidate, probe_dir)
                if probe.ok:
                    return RuntimeInfo("python", CodeLanguage.PYTHON, RuntimeStatus.AVAILABLE, str(candidate),
                                       probe.version, "discovered interpreter", True, PYTHON_LIMITATIONS)
                rejected = probe.detail
            return RuntimeInfo("python", CodeLanguage.PYTHON, RuntimeStatus.NOT_INSTALLED,
                               detail="no supported Python (>= 3.11) interpreter found" +
                                      (f" (last candidate: {rejected})" if rejected else ""))

    def validate(self, code: str, runtime: RuntimeInfo, scratch: Path) -> ValidationOutcome:
        """``ast.parse`` only: parsing never executes or imports anything."""
        try:
            ast.parse(code, filename="<jarvis-exec>", mode="exec")
        except SyntaxError as exc:
            return ValidationOutcome(False, ErrorCode.INVALID_SYNTAX, exc.msg or "syntax error", exc.lineno,
                                     exc.offset, "python-ast")
        except (ValueError, RecursionError, MemoryError) as exc:
            return ValidationOutcome(False, ErrorCode.INVALID_SYNTAX, f"{type(exc).__name__}: cannot parse",
                                     validator="python-ast")
        return ValidationOutcome(True, validator="python-ast")

    def build_command(self, runtime: RuntimeInfo, run_dir: Path) -> list[str]:
        # The restricted runner builds the real argv itself: [python, -I, -S, -c, <guarded child>].
        return [str(runtime.executable), "-I", "-S", "-c", "<restricted-runner>"]

    def execute(self, request, runtime, run_dir, cancel_event) -> BackendOutcome:
        pids: list[int] = []
        runner = RestrictedPythonRunner(run_dir, python_executable=runtime.executable)
        result = runner.run(request.code, request.effective_timeout, cancel_event=cancel_event,
                            on_process=lambda p: pids.append(p.pid))
        limit = request.effective_output_limit
        text = result.output or ""
        marker = "\n[stderr]\n"
        stdout, _, stderr_part = text.partition(marker)
        stderr = (stderr_part + ("\n" if stderr_part and result.error else "") + (result.error or "")) if not result.ok \
            else stderr_part
        out = BackendOutcome(stdout=stdout, stderr=stderr, exit_code=result.exit_code, pid=pids[0] if pids else None)
        out.stdout_truncated = len(out.stdout) > limit
        out.stderr_truncated = len(out.stderr) > limit
        out.stdout, out.stderr = out.stdout[:limit], out.stderr[:limit]
        if "[вывод обрезан" in out.stdout[-80:] or "[вывод обрезан" in stderr[-80:]:
            out.stdout_truncated = True
        if result.cancelled:
            out.cancelled, out.exit_code = True, out.exit_code if out.exit_code is not None else -9
            out.error_code, out.error_message = ErrorCode.CANCELLED, "execution was cancelled"
        elif result.duration_limited:
            out.timed_out = True
            out.error_code, out.error_message = ErrorCode.TIMEOUT, result.error
        elif not result.ok:
            guarded = "in visit_" in result.error or "ограниченном режиме" in result.error
            first = (result.error.splitlines() or [""])[0]
            if result.error.startswith("Не удалось") or result.error.startswith("Ошибка обмена"):
                out.error_code = ErrorCode.SPAWN_FAILED if "Job Object" not in result.error else ErrorCode.ISOLATION_FAILED
            else:
                out.error_code = ErrorCode.RESTRICTED_FEATURE if guarded else ErrorCode.RUNTIME_ERROR
            out.error_message = first[:500]
            m = re.search(r'File "<jarvis-chat>", line (\d+)', result.error)
            out.error_line = int(m.group(1)) if m else None
            if out.exit_code in (0, None):
                out.exit_code = 1      # the runner reports script failures via JSON with a clean exit
        return out


# ---------------------------------------------------------------------------------------------
NODE_LIMITATIONS_BASE = (
    "Same-user child process; NOT an OS sandbox. It keeps every permission of the Jarvis user account "
    "(except where the Node Permission Model below is verified).",
    "Network: NOT restricted. Node can open sockets and make HTTP requests.",
    "Windows Job Object (kill-on-close, process memory cap, active-process cap, UI restrictions) is applied "
    "on Windows but is UNVERIFIED on real Windows in this repository's test environment.",
    "No restricted token / AppContainer: not implemented.",
)
NODE_FS_ENFORCED = ("Filesystem: Node Permission Model verified at discovery by a live probe - reads and writes "
                    "limited to the per-run workspace; child_process, workers and native addons are denied by Node.",)
NODE_FS_NOT_ENFORCED = ("Filesystem: NOT restricted - this Node.js has no verified Permission Model, so the program "
                        "can read/write whatever the Jarvis user can.",)


class NodeBackend(RuntimeBackend):
    runtime_id = "node"
    language = CodeLanguage.JAVASCRIPT
    CHECK_TIMEOUT_S = 10.0

    def __init__(self, configured_path: str | Path | None = None, *, use_permission_model: bool = True) -> None:
        self._configured = configured_path
        self._use_perm = use_permission_model
        self._info: RuntimeInfo | None = None
        self._perm_flag: str | None = None
        self._lock = threading.Lock()

    def discover(self, refresh: bool = False) -> RuntimeInfo:
        with self._lock:
            if self._info is not None and not refresh:
                return self._info
            self._info = self._discover()
            return self._info

    def _node_dirs(self) -> list[str]:
        import os
        if not IS_WINDOWS:
            return ["/usr/local/bin", "/usr/bin"]
        dirs = []
        for var, sub in (("ProgramFiles", "nodejs"), ("ProgramW6432", "nodejs"), ("ProgramFiles(x86)", "nodejs"),
                         ("LOCALAPPDATA", "Programs/nodejs")):
            base = os.environ.get(var)
            if base and os.path.isabs(base):
                dirs.append(str(Path(base) / sub))
        return dirs

    def _discover(self) -> RuntimeInfo:
        import tempfile
        self._perm_flag = None
        with tempfile.TemporaryDirectory(prefix="jarvis-probe-") as tmp:
            probe_dir = Path(tmp)
            if self._configured is not None:
                path, why = discovery.check_explicit_path(self._configured, (r"node(js)?",))
                if path is None:
                    return RuntimeInfo("node", CodeLanguage.JAVASCRIPT, RuntimeStatus.INVALID, detail=why)
                candidates = [path]
            else:
                candidates = discovery.find_executables(("node",), self._node_dirs())
            if not candidates:
                return RuntimeInfo("node", CodeLanguage.JAVASCRIPT, RuntimeStatus.NOT_INSTALLED,
                                   detail="Node.js (node.exe) was not found; it is never installed automatically")
            last = ""
            for cand in candidates:
                probe = discovery.probe_node(cand, probe_dir)
                if probe.ok:
                    flag = self._probe_permission_model(cand, probe_dir) if self._use_perm else None
                    self._perm_flag = flag
                    lim = NODE_LIMITATIONS_BASE + (NODE_FS_ENFORCED if flag else NODE_FS_NOT_ENFORCED)
                    return RuntimeInfo("node", CodeLanguage.JAVASCRIPT, RuntimeStatus.AVAILABLE, str(cand),
                                       probe.version, "configured Node.js" if self._configured else "discovered Node.js",
                                       True, lim)
                last = probe.detail
            return RuntimeInfo("node", CodeLanguage.JAVASCRIPT, RuntimeStatus.INVALID,
                               str(candidates[0]), None, last or "no usable Node.js")

    def _probe_permission_model(self, exe: Path, probe_dir: Path) -> str | None:
        """Enable the Node Permission Model only after PROVING that it denies an outside read."""
        outside = probe_dir / "outside.txt"
        inside = probe_dir / "inside"
        inside.mkdir(exist_ok=True)
        outside.write_text("x", encoding="utf-8")
        script = inside / "main.js"
        script.write_text(
            "const fs=require('fs');let r='';try{fs.readFileSync(process.argv[2]);r='READ'}catch(e){r=e.code}"
            "try{fs.writeFileSync('w.txt','1');r+=' WROTE'}catch(e){r+=' '+e.code}"
            "let c='';try{require('child_process').execSync('node -v')}catch(e){c=e.code}console.log(r+'|'+c)\n",
            encoding="utf-8")
        for flag in ("--permission", "--experimental-permission"):
            argv = [str(exe), flag, f"--allow-fs-read={inside}", f"--allow-fs-write={inside}", "main.js", str(outside)]
            out = run_controlled(argv, cwd=inside, env=build_child_env(inside), timeout_s=discovery.PROBE_TIMEOUT_S,
                                 output_limit=2000)
            if out.exit_code == 0 and out.stdout.strip() == "ERR_ACCESS_DENIED WROTE|ERR_ACCESS_DENIED":
                return flag
        return None

    # --- validation / commands -------------------------------------------------------------
    def _env(self, home: Path) -> dict[str, str]:
        return build_child_env(home)

    def validate(self, code: str, runtime: RuntimeInfo, scratch: Path) -> ValidationOutcome:
        """``node --check`` on a unique temp file in ``scratch`` (which the engine removes)."""
        scratch.mkdir(parents=True, exist_ok=True)
        (scratch / "tmp").mkdir(exist_ok=True)
        try:
            write_source(scratch, "check.js", code)
        except Exception as exc:
            return ValidationOutcome(False, ErrorCode.INVALID_WORKSPACE, f"cannot stage source: {exc}")
        out = run_controlled([str(runtime.executable), "--check", "check.js"], cwd=scratch, env=self._env(scratch),
                             timeout_s=self.CHECK_TIMEOUT_S, output_limit=8000)
        if out.spawn_error:
            return ValidationOutcome(False, ErrorCode.RUNTIME_INVALID, "Node.js could not be started",
                                     validator="node --check")
        if out.timed_out:
            return ValidationOutcome(False, ErrorCode.RUNTIME_INVALID, "syntax check timed out", validator="node --check")
        if out.exit_code == 0:
            return ValidationOutcome(True, validator="node --check")
        return self._parse_check_error(out.stderr)

    @staticmethod
    def _parse_check_error(stderr: str) -> ValidationOutcome:
        text = stderr.replace("\r\n", "\n")
        line = None
        m = re.search(r"check\.js:(\d+)", text)
        if m:
            line = int(m.group(1))
        msg = ""
        for ln in text.splitlines():
            if re.match(r"^\w*Error: ", ln):
                msg = ln
                break
        return ValidationOutcome(False, ErrorCode.INVALID_SYNTAX, (msg or "syntax error")[:300], line, None,
                                 "node --check")

    def build_command(self, runtime: RuntimeInfo, run_dir: Path) -> list[str]:
        cmd = [str(runtime.executable)]
        if self._perm_flag:
            cmd += [self._perm_flag, f"--allow-fs-read={run_dir}", f"--allow-fs-write={run_dir}"]
        cmd.append("main.js")
        return cmd

    def execute(self, request, runtime, run_dir, cancel_event, *, popen=None, job_factory=None, use_job=None,
                killer=None) -> BackendOutcome:
        try:
            write_source(run_dir, "main.js", request.code)
        except Exception as exc:
            return BackendOutcome(error_code=ErrorCode.INVALID_WORKSPACE, error_message=str(exc))
        extra = {}
        if popen is not None:
            extra["popen"] = popen
        if killer is not None:
            extra["killer"] = killer
        proc = run_controlled(self.build_command(runtime, run_dir), cwd=run_dir, env=self._env(run_dir),
                              timeout_s=request.effective_timeout, output_limit=request.effective_output_limit,
                              cancel_event=cancel_event, job_factory=job_factory, use_job=use_job, **extra)
        res = BackendOutcome(proc.stdout, proc.stderr.replace(str(run_dir), "<workspace>"), proc.exit_code,
                             proc.timed_out, proc.cancelled, proc.stdout_truncated, proc.stderr_truncated, pid=proc.pid)
        if proc.spawn_error:
            res.error_code, res.error_message = ErrorCode.SPAWN_FAILED, proc.spawn_error[:300]
        elif proc.isolation_error:
            res.error_code, res.error_message = ErrorCode.ISOLATION_FAILED, proc.isolation_error[:300]
        elif proc.cancelled:
            res.error_code, res.error_message = ErrorCode.CANCELLED, "execution was cancelled"
        elif proc.timed_out:
            res.error_code = ErrorCode.TIMEOUT
            res.error_message = f"time limit exceeded ({request.effective_timeout:g} s); process tree terminated"
        elif proc.exit_code != 0:
            lines = [ln for ln in res.stderr.splitlines() if ln.strip()]
            first = next((ln for ln in reversed(lines) if re.match(r"^\w*Error\b", ln)), lines[0] if lines else "")
            res.error_code = ErrorCode.RUNTIME_ERROR
            res.error_message = f"process exited with code {proc.exit_code}" + (f": {first[:300]}" if first else "")
        return res


# ---------------------------------------------------------------------------------------------
class RuntimeRegistry:
    """language -> backend. Extensible: ``register()`` replaces or adds a backend."""

    def __init__(self, backends: list[RuntimeBackend] | None = None, *, python_path=None, node_path=None) -> None:
        self._backends: dict[CodeLanguage, RuntimeBackend] = {}
        for b in backends if backends is not None else [PythonBackend(python_path), NodeBackend(node_path)]:
            self.register(b)
        for lang in CodeLanguage:
            if lang not in self._backends:
                self.register(UnsupportedBackend(lang))

    def register(self, backend: RuntimeBackend) -> None:
        self._backends[backend.language] = backend

    def backend(self, language: CodeLanguage) -> RuntimeBackend:
        return self._backends.get(language) or UnsupportedBackend(language)

    def info(self, language: CodeLanguage, refresh: bool = False) -> RuntimeInfo:
        return self.backend(language).discover(refresh)

    def all_info(self, refresh: bool = False) -> dict[CodeLanguage, RuntimeInfo]:
        return {lang: b.discover(refresh) for lang, b in self._backends.items()}

    def executable_languages(self) -> list[CodeLanguage]:
        return [lang for lang, b in self._backends.items() if not isinstance(b, UnsupportedBackend)]
