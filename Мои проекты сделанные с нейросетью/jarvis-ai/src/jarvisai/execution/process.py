"""Controlled child-process execution: filtered environment, bounded output, timeout,
cancellation, process-tree termination. ``shell`` is never used and argv is always a list.

THIS IS NOT A SANDBOX. A same-user subprocess keeps every permission of the Jarvis user account.
What is actually enforced is listed in ``docs/STAGE_6_4B_EXECUTION_ENGINE.md``.
"""
from __future__ import annotations

import codecs
import ctypes
import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

IS_WINDOWS = os.name == "nt"
_SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH|LICENSE|COOKIE|SESSION)", re.I)
#: Variables that change interpreter behaviour and must never reach the child.
_FORBIDDEN_NAMES = frozenset({"NODE_OPTIONS", "NODE_PATH", "NODE_EXTRA_CA_CERTS", "PYTHONPATH", "PYTHONSTARTUP",
                              "PYTHONHOME", "PYTHONINSPECT", "LD_PRELOAD", "LD_LIBRARY_PATH", "DYLD_INSERT_LIBRARIES"})


def build_child_env(home: Path, *, extra: Mapping[str, str] | None = None,
                    host_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build the environment from an ALLOW-LIST. Nothing is inherited from the application.

    ``home`` (the per-run directory) becomes HOME/USERPROFILE/APPDATA/TEMP so well-behaved programs
    write there. On Windows only SYSTEMROOT/WINDIR are copied, because the Windows runtime and Node
    need them to initialise (they contain no secrets). ``extra`` entries whose names look like
    secrets or that alter interpreter behaviour are dropped.
    """
    host = os.environ if host_env is None else host_env
    home_s = str(home)
    tmp = str(Path(home) / "tmp")
    env = {"HOME": home_s, "USERPROFILE": home_s, "TMP": tmp, "TEMP": tmp, "TMPDIR": tmp,
           "APPDATA": str(Path(home) / "appdata"), "LOCALAPPDATA": str(Path(home) / "localappdata"),
           "LANG": "C.UTF-8", "NO_COLOR": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    for name in ("SYSTEMROOT", "WINDIR"):
        value = host.get(name) or host.get(name.title()) or host.get(name.lower())
        if value and os.path.isabs(value):
            env[name] = value
    for key, value in (extra or {}).items():
        k = str(key)
        if not k or "=" in k or "\x00" in k or "\x00" in str(value):
            continue
        if _SECRET_NAME.search(k) or k.upper() in _FORBIDDEN_NAMES:
            continue
        env[k] = str(value)
    return env


# --------------------------------------------------------------------------------------------
# Windows Job Object (ctypes; kernel32 is injectable so the call sequence is unit-testable on any OS)
# --------------------------------------------------------------------------------------------
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_UILIMIT_ALL = 0x000000FF   # handles, clipboard r/w, system params, display, atoms, desktop, ExitWindows
JobObjectBasicUIRestrictions = 4
JobObjectExtendedLimitInformation = 9


class JobError(RuntimeError):
    pass


def _job_structs():
    from ctypes import wintypes

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class UI(ctypes.Structure):
        _fields_ = [("UIRestrictionClass", wintypes.DWORD)]

    return EXTENDED, UI


class WindowsJob:
    """Kill-on-close job with a process-memory cap, an active-process cap and UI restrictions.

    UNVERIFIED on real Windows in this repository's test environment (Linux); the unit tests use a
    fake kernel32 and only check the call sequence and the fail-closed behaviour.
    """

    def __init__(self, kernel32=None, *, memory_limit: int = 1024 * 1024 * 1024, active_processes: int = 16) -> None:
        self._k = kernel32 if kernel32 is not None else getattr(getattr(ctypes, "windll", None), "kernel32", None)
        if self._k is None:
            raise JobError("kernel32 is not available")
        self.memory_limit, self.active_processes = int(memory_limit), int(active_processes)
        self._handle = None

    def create(self) -> None:
        handle = self._k.CreateJobObjectW(None, None)
        if not handle:
            raise JobError("CreateJobObjectW failed")
        self._handle = handle
        extended_t, ui_t = _job_structs()
        info = extended_t()
        info.BasicLimitInformation.LimitFlags = (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_PROCESS_MEMORY |
                                                 JOB_OBJECT_LIMIT_ACTIVE_PROCESS | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION)
        info.BasicLimitInformation.ActiveProcessLimit = self.active_processes
        info.ProcessMemoryLimit = self.memory_limit
        if not self._k.SetInformationJobObject(handle, JobObjectExtendedLimitInformation, ctypes.byref(info),
                                               ctypes.sizeof(info)):
            self.close()
            raise JobError("SetInformationJobObject(limits) failed")
        ui = ui_t(JOB_OBJECT_UILIMIT_ALL)
        if not self._k.SetInformationJobObject(handle, JobObjectBasicUIRestrictions, ctypes.byref(ui),
                                               ctypes.sizeof(ui)):
            self.close()
            raise JobError("SetInformationJobObject(ui) failed")

    def assign(self, process_handle: int) -> None:
        if self._handle is None or not self._k.AssignProcessToJobObject(self._handle, int(process_handle)):
            raise JobError("AssignProcessToJobObject failed")

    def terminate(self) -> None:
        if self._handle is not None:
            self._k.TerminateJobObject(self._handle, 1)

    def close(self) -> None:
        if self._handle is not None:
            try:
                self._k.CloseHandle(self._handle)
            finally:
                self._handle = None


# --------------------------------------------------------------------------------------------
def kill_process_tree(process: subprocess.Popen, job: "WindowsJob | None" = None) -> None:
    """Terminate the process and its descendants. Best effort, never raises."""
    if job is not None:
        try:
            job.terminate()
        except Exception:
            pass
    try:
        import psutil
        try:
            for child in psutil.Process(process.pid).children(recursive=True):
                try:
                    child.kill()
                except Exception:
                    pass
        except psutil.Error:
            pass
    except ImportError:
        pass
    if not IS_WINDOWS:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        process.kill()
    except OSError:
        pass


@dataclass
class ProcessOutcome:
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    timed_out: bool = False
    cancelled: bool = False
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    duration_s: float = 0.0
    spawn_error: str = ""
    isolation_error: str = ""
    pid: int | None = None


class _Reader(threading.Thread):
    def __init__(self, stream, limit: int) -> None:
        super().__init__(daemon=True)
        self._stream, self._limit = stream, limit
        self._dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.parts: list[str] = []
        self.size = 0
        self.truncated = False

    def run(self) -> None:
        try:
            while True:
                chunk = self._stream.read1(8192) if hasattr(self._stream, "read1") else self._stream.read(8192)
                if not chunk:
                    break
                text = self._dec.decode(chunk)
                room = self._limit - self.size
                if room > 0:
                    piece = text[:room]
                    self.parts.append(piece)
                    self.size += len(piece)
                if len(text) > max(0, room):
                    self.truncated = True      # keep draining so the child never blocks on a full pipe
        except (OSError, ValueError):
            pass

    @property
    def text(self) -> str:
        return "".join(self.parts)


def run_controlled(argv: list[str], *, cwd: Path, env: Mapping[str, str], timeout_s: float, output_limit: int,
                   cancel_event: threading.Event | None = None, use_job: bool | None = None,
                   job_factory: Callable[[], WindowsJob] | None = None,
                   on_start: Callable[[subprocess.Popen], None] | None = None,
                   popen: Callable[..., subprocess.Popen] = subprocess.Popen,
                   killer: Callable[[subprocess.Popen, "WindowsJob | None"], None] = kill_process_tree) -> ProcessOutcome:
    """Run ``argv`` (a list, shell=False) and supervise it. Never raises."""
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise TypeError("argv must be a non-empty list of strings")
    out = ProcessOutcome()
    started = time.monotonic()
    if cancel_event is not None and cancel_event.is_set():
        out.cancelled = True
        return out
    kwargs: dict = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(cwd),
                        env=dict(env), shell=False, close_fds=True)
    if IS_WINDOWS:
        kwargs["creationflags"] = (getattr(subprocess, "CREATE_NO_WINDOW", 0) |
                                   getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    else:
        kwargs["start_new_session"] = True
    job = None
    try:
        process = popen(argv, **kwargs)
    except (OSError, ValueError) as exc:
        out.spawn_error = f"{type(exc).__name__}: {exc}"
        out.duration_s = time.monotonic() - started
        return out
    out.pid = process.pid
    if on_start is not None:
        try:
            on_start(process)
        except Exception:
            pass
    if use_job if use_job is not None else IS_WINDOWS:
        try:
            job = (job_factory or WindowsJob)()
            job.create()
            job.assign(getattr(process, "_handle", 0))
        except Exception as exc:                      # fail closed, like the existing Python runner
            killer(process, job)
            _finish(process, out)
            for stream in (process.stdout, process.stderr):
                try:
                    stream.close()
                except Exception:
                    pass
            if job is not None:
                try:
                    job.close()
                except Exception:
                    pass
            out.isolation_error = f"Job Object could not be applied: {exc}"
            out.duration_s = time.monotonic() - started
            return out
    limit = max(1, int(output_limit))
    readers = (_Reader(process.stdout, limit), _Reader(process.stderr, limit))
    for r in readers:
        r.start()
    deadline = started + float(timeout_s)
    try:
        while process.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                out.cancelled = True
                break
            if time.monotonic() >= deadline:
                out.timed_out = True
                break
            time.sleep(0.02)
        if out.cancelled or out.timed_out:
            killer(process, job)
        _finish(process, out)
        # No sweep after a NORMAL exit on POSIX: the pid is already reaped and may be reused, so
        # killing its process group could hit an unrelated process. On Windows the job is closed
        # below with KILL_ON_JOB_CLOSE, which removes any descendants the program left behind.
    finally:
        for r in readers:
            r.join(timeout=2.0)
        for stream in (process.stdout, process.stderr):
            try:
                stream.close()
            except Exception:
                pass
        if job is not None:
            try:
                job.close()
            except Exception:
                pass
    out.stdout, out.stderr = readers[0].text, readers[1].text
    out.stdout_truncated, out.stderr_truncated = readers[0].truncated, readers[1].truncated
    out.duration_s = time.monotonic() - started
    return out


def _finish(process: subprocess.Popen, out: ProcessOutcome) -> None:
    try:
        out.exit_code = process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
            out.exit_code = process.wait(timeout=5)
        except Exception:
            out.exit_code = None
