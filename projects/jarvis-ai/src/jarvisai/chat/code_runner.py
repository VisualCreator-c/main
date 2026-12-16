"""Ограниченный запуск Python-фрагментов для ручного запуска из окна чата.

Это не ОС-песочница. Код выполняется дочерним процессом с правами текущего пользователя,
но AST-проверка ограничивает API, импорт разрешён только для стандартных безопасных модулей,
а open() перенаправлен в отдельную папку JarvisAI/code_workspace.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

MAX_CODE_CHARS = 30_000
MAX_OUTPUT_CHARS = 160_000
DEFAULT_TIMEOUT = 8.0
MAX_TIMEOUT = 15.0

_CHILD = r'''
import ast, builtins, io, json, os, sys, traceback
from pathlib import Path

request = json.loads(sys.stdin.read())
root = Path(request["workspace"]).resolve()
if os.name != "nt":
    try:
        import resource
        memory = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        cpu = max(2, int(float(request.get("timeout", 8))) + 1)
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
        resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024, 8 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    except (ImportError, OSError, ValueError):
        pass
code = request["code"]
MAX_OUT = 160000

class Capture:
    def __init__(self): self.parts, self.size, self.truncated = [], 0, False
    def write(self, value):
        value = str(value)
        room = MAX_OUT - self.size
        if room > 0:
            piece = value[:room]
            self.parts.append(piece)
            self.size += len(piece)
        if len(value) > max(0, room): self.truncated = True
        return len(value)
    def flush(self): pass
    def getvalue(self): return "".join(self.parts)

out, err = Capture(), Capture()
sys.stdout, sys.stderr = out, err
ALLOWED = {"math", "random", "statistics", "datetime", "json", "re", "collections",
           "itertools", "decimal", "fractions", "textwrap",
           "csv", "hashlib", "base64", "heapq", "bisect"}
BANNED_NAMES = {"eval", "exec", "compile", "globals", "locals", "vars", "dir", "getattr",
                "setattr", "delattr", "input", "breakpoint", "help", "exit", "quit",
                "memoryview", "type", "object", "super", "__builtins__"}

class Guard(ast.NodeVisitor):
    def visit_Import(self, node):
        for alias in node.names:
            if "." in alias.name or alias.name not in ALLOWED or (alias.asname or "").startswith("_"):
                raise ValueError("Импорт запрещён: " + alias.name)
    def visit_ImportFrom(self, node):
        if node.level or not node.module or "." in node.module or node.module not in ALLOWED:
            raise ValueError("Импорт запрещён: " + str(node.module))
        for alias in node.names:
            if alias.name.startswith("_") or (alias.asname or "").startswith("_"):
                raise ValueError("Импорт внутренних атрибутов запрещён")
    def visit_Attribute(self, node):
        if node.attr.startswith("_"):
            raise ValueError("Доступ к внутренним атрибутам запрещён")
        self.generic_visit(node)
    def visit_Call(self, node):
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"format", "format_map"}:
            raise ValueError("Методы строк format/format_map отключены в ограниченном режиме")
        self.generic_visit(node)
    def visit_Name(self, node):
        if node.id.startswith("_") or node.id in BANNED_NAMES:
            raise ValueError("Имя запрещено: " + node.id)
    def visit_ClassDef(self, node): raise ValueError("Объявление классов в ограниченном режиме отключено")
    def visit_AsyncFunctionDef(self, node): raise ValueError("Асинхронный код в ограниченном режиме отключён")
    def visit_Await(self, node): raise ValueError("await запрещён")
    def visit_Yield(self, node): raise ValueError("yield запрещён")
    def visit_YieldFrom(self, node): raise ValueError("yield запрещён")
    def visit_Global(self, node): raise ValueError("global запрещён")
    def visit_Nonlocal(self, node): raise ValueError("nonlocal запрещён")

MAX_WORKSPACE_BYTES = 8 * 1024 * 1024

def workspace_size():
    total = 0
    for item in root.rglob("*"):
        try:
            if item.is_file(): total += item.stat().st_size
        except OSError: pass
    return total

class WorkspaceFile:
    def __init__(self, handle): self._handle = handle
    def write(self, value):
        path = Path(self._handle.name)
        try: old_size = path.stat().st_size
        except OSError: old_size = 0
        position = self._handle.tell()
        byte_count = len(value) if isinstance(value, bytes) else len(str(value).encode("utf-8"))
        new_size = max(old_size, position + byte_count)
        if workspace_size() + max(0, new_size - old_size) > MAX_WORKSPACE_BYTES:
            raise ValueError("Лимит размера файлов рабочей папки — 8 МиБ")
        return self._handle.write(value)
    def writelines(self, values):
        for value in values: self.write(value)
    def truncate(self, size=None):
        new_size = self._handle.tell() if size is None else int(size)
        path = Path(self._handle.name)
        try: old_size = path.stat().st_size
        except OSError: old_size = 0
        if workspace_size() + max(0, new_size - old_size) > MAX_WORKSPACE_BYTES:
            raise ValueError("Лимит размера файлов рабочей папки — 8 МиБ")
        return self._handle.truncate(size)
    def __enter__(self): self._handle.__enter__(); return self
    def __exit__(self, *args): return self._handle.__exit__(*args)
    def __iter__(self): return self
    def __next__(self): return next(self._handle)
    def __getattr__(self, name):
        if name.startswith("_"): raise AttributeError(name)
        return getattr(self._handle, name)

def workspace_open(file, mode="r", *, encoding="utf-8", newline=None):
    mode = str(mode)
    if mode not in {"r", "w", "a", "x", "rt", "wt", "at", "xt", "rb", "wb", "ab", "xb"}:
        raise ValueError("Разрешены только режимы чтения/записи без +")
    candidate = (root / str(file)).resolve()
    try: candidate.relative_to(root)
    except ValueError: raise ValueError("Файл должен находиться внутри папки code_workspace")
    candidate.parent.mkdir(parents=True, exist_ok=True)
    kwargs = {} if "b" in mode else {"encoding": encoding, "newline": newline}
    handle = builtins.open(candidate, mode, **kwargs)
    return WorkspaceFile(handle) if any(flag in mode for flag in ("w", "a", "x")) else handle

def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in ALLOWED:
        raise ImportError("Этот модуль недоступен в ограниченном режиме: " + name)
    return __import__(name, globals, locals, fromlist, level)

SAFE_BUILTINS = {name: getattr(builtins, name) for name in (
    "print", "len", "range", "enumerate", "zip", "map", "filter", "sum", "min", "max",
    "sorted", "any", "all", "abs", "round", "pow", "divmod", "chr", "ord", "bin", "hex",
    "oct", "int", "float", "str", "bool", "bytes", "list", "tuple", "dict", "set",
    "frozenset", "complex", "slice", "isinstance", "issubclass", "callable", "repr",
    "iter", "next", "reversed", "property", "staticmethod", "classmethod", "Exception",
    "ValueError", "TypeError", "KeyError", "IndexError", "ZeroDivisionError", "AssertionError",
    "RuntimeError", "StopIteration")}
SAFE_BUILTINS["open"] = workspace_open
SAFE_BUILTINS["__import__"] = safe_import

result = {"ok": False, "output": "", "error": ""}
try:
    tree = ast.parse(code, filename="<jarvis-chat>", mode="exec")
    Guard().visit(tree)
    compiled = compile(tree, "<jarvis-chat>", "exec", dont_inherit=True)
    namespace = {"__builtins__": SAFE_BUILTINS}
    exec(compiled, namespace, namespace)
    result["ok"] = True
except BaseException as exc:
    result["error"] = f"{type(exc).__name__}: {exc}\n" + traceback.format_exc(limit=5)
result["output"] = out.getvalue() + ("\n[stderr]\n" + err.getvalue() if err.getvalue() else "")
if out.truncated or err.truncated: result["output"] += "\n[вывод обрезан: превышен лимит]"
sys.__stdout__.write(json.dumps(result, ensure_ascii=False))
'''


@dataclass(frozen=True)
class CodeRunResult:
    ok: bool
    output: str = ""
    error: str = ""
    workspace: str = ""
    duration_limited: bool = False
    #: Stage 6.4B additions (defaults keep every earlier caller working unchanged).
    cancelled: bool = False
    exit_code: int | None = None


_CANCEL_POLL_S = 0.05


class RestrictedPythonRunner:
    """Runs a snippet in a child interpreter under the AST guard shown in ``_CHILD``.

    ``python_executable`` (Stage 6.4B) selects the interpreter; the default stays ``sys.executable``.
    """

    def __init__(self, workspace: str | Path, python_executable: str | Path | None = None) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.python_executable = str(python_executable) if python_executable else sys.executable

    def run(self, code: str, timeout_s: float = DEFAULT_TIMEOUT, *,
            cancel_event: threading.Event | None = None,
            on_process: Callable[[subprocess.Popen], None] | None = None) -> CodeRunResult:
        """``cancel_event`` (Stage 6.4B): when set, the child is killed and ``cancelled`` is reported.
        ``on_process`` is called with the Popen right after the start (used for cleanup bookkeeping)."""
        code = str(code or "")
        if not code.strip():
            return CodeRunResult(False, error="Код пустой", workspace=str(self.workspace))
        if len(code) > MAX_CODE_CHARS:
            return CodeRunResult(False, error=f"Код слишком большой (лимит {MAX_CODE_CHARS} символов)",
                                 workspace=str(self.workspace))
        timeout = max(1.0, min(float(timeout_s), MAX_TIMEOUT))
        self.workspace.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"code": code, "workspace": str(self.workspace), "timeout": timeout}, ensure_ascii=False)
        env = {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        job = None
        try:
            process = subprocess.Popen(
                [self.python_executable, "-I", "-S", "-c", _CHILD], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                cwd=str(self.workspace), env=env, creationflags=creationflags,
            )
        except OSError as exc:
            return CodeRunResult(False, error=f"Не удалось запустить Python: {exc}", workspace=str(self.workspace))

        if on_process is not None:
            try:
                on_process(process)
            except Exception:  # bookkeeping hook must never break the run
                pass
        if os.name == "nt":
            try:
                import win32api
                import win32job
                job = win32job.CreateJobObject(None, "")
                info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
                flags = win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY | win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                info["BasicLimitInformation"]["LimitFlags"] |= flags
                info["ProcessMemoryLimit"] = 512 * 1024 * 1024
                win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
                win32job.AssignProcessToJobObject(job, process._handle)
            except Exception as exc:
                process.kill()
                process.wait(timeout=2)
                if job is not None:
                    try:
                        win32api.CloseHandle(job)
                    except Exception:
                        pass
                return CodeRunResult(False, error=f"Не удалось включить лимит памяти Windows Job Object: {exc}",
                                     workspace=str(self.workspace))
        deadline = time.monotonic() + timeout
        pending: str | None = payload
        try:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    process.kill()
                    process.communicate()
                    return CodeRunResult(False, error="Выполнение отменено пользователем. Процесс остановлен.",
                                         workspace=str(self.workspace), cancelled=True,
                                         exit_code=process.returncode)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(process.args, timeout)
                try:
                    stdout, stderr = process.communicate(pending, timeout=min(_CANCEL_POLL_S, remaining))
                    break
                except subprocess.TimeoutExpired:
                    pending = None  # stdin was already handed over by the first communicate()
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            return CodeRunResult(False, error=f"Превышен лимит времени ({timeout:g} с). Процесс остановлен.",
                                 workspace=str(self.workspace), duration_limited=True,
                                 exit_code=process.returncode)
        except OSError as exc:
            process.kill()
            process.communicate()
            return CodeRunResult(False, error=f"Ошибка обмена с Python-процессом: {exc}", workspace=str(self.workspace))
        finally:
            if job is not None:
                try:
                    import win32api
                    win32api.CloseHandle(job)
                except Exception:
                    pass
        try:
            data = json.loads(stdout)
        except (json.JSONDecodeError, TypeError):
            detail = (stderr or stdout or "нет вывода")[-4000:]
            return CodeRunResult(False, error=f"Процесс Python завершился с кодом {process.returncode}: {detail}",
                                 workspace=str(self.workspace), exit_code=process.returncode)
        return CodeRunResult(bool(data.get("ok")), str(data.get("output", "")),
                             str(data.get("error", "")), str(self.workspace), exit_code=process.returncode)
