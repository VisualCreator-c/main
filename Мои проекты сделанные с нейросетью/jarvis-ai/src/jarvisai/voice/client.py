"""Клиент voice-worker на стороне главного приложения: запуск, рукопожатие, отправка, перезапуск при сбое.

Не зависит от Qt: транспорт (QProcess в приложении, subprocess в тестах/скриптах) и планировщик
отложенных вызовов внедряются. Все методы вызываются из одного потока (главного).
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from typing import Any, Callable, Protocol

from jarvisai.ipc import protocol as P

log = logging.getLogger(__name__)
RESTART_BACKOFF = (1.0, 2.0, 5.0)
STABLE_SECONDS = 60.0
MAX_QUEUED = 50


class Transport(Protocol):
    def start(self, on_line: Callable[[bytes], None], on_exit: Callable[[int | None], None]) -> None: ...
    def write(self, data: bytes) -> bool: ...
    def stop(self, grace_seconds: float) -> None: ...      # просит завершиться и добивает по истечении срока
    def running(self) -> bool: ...


def worker_command(name: str = "voice") -> list[str]:
    """Команда запуска воркера: из исходников — `python -m jarvisai`, из сборки PyInstaller — сам exe."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--worker", name]
    return [sys.executable, "-m", "jarvisai", "--worker", name]


class SubprocessTransport:
    """Транспорт на subprocess (тесты, скрипты диагностики). Чтение stdout — в отдельном потоке."""

    def __init__(self, command: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        self._cmd = command or worker_command()
        self._env = env
        self._proc: subprocess.Popen[bytes] | None = None

    def start(self, on_line, on_exit) -> None:
        env = dict(os.environ if self._env is None else self._env)
        self._proc = subprocess.Popen(self._cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, env=env)
        proc = self._proc

        def reader() -> None:
            assert proc.stdout is not None
            try:
                for line in iter(proc.stdout.readline, b""):
                    on_line(line)
            except (OSError, ValueError):             # stdout закрыт при stop()
                pass
            self._close_stream(proc.stdout)
            self._close_stream(proc.stdin)            # без этого дескриптор stdin утекал при падении worker-а
            on_exit(proc.wait())

        threading.Thread(target=reader, name="worker-reader", daemon=True).start()

    def write(self, data: bytes) -> bool:
        proc = self._proc
        if proc is None or proc.stdin is None:
            return False
        try:
            written = proc.stdin.write(data)
            proc.stdin.flush()
        except (OSError, ValueError):   # stdin closed or the worker exited
            return False
        return written == len(data)

    def stop(self, grace_seconds: float) -> None:
        """Корректное завершение: закрыть stdin (EOF → worker выходит сам), дождаться, иначе kill; всегда reap.

        Безопасно при повторном вызове и если процесс уже завершился. stdin закрывается в любом случае, даже когда
        ``close()`` бросает BrokenPipeError (остаточный буфер при мёртвом потоке). stdout принадлежит потоку-читателю.
        """
        proc = self._proc
        if proc is None:
            return
        self._close_stream(proc.stdin)
        try:
            proc.wait(timeout=grace_seconds)
        except (subprocess.TimeoutExpired, OSError):
            try:
                proc.kill()
            except OSError:
                pass                                  # уже завершился
            try:
                proc.wait(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                pass

    @staticmethod
    def _close_stream(stream) -> None:
        """Идемпотентное закрытие потока; сбой flush не оставляет открытым сырой дескриптор."""
        if stream is None:
            return
        try:
            stream.close()
        except (BrokenPipeError, OSError, ValueError):
            try:
                raw = getattr(stream, "raw", None)
                if raw is not None:
                    raw.close()
            except (OSError, ValueError):
                pass

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None


class WorkerClient:
    """Состояния: stopped → starting → ready; при падении — перезапуск с задержкой (до 3 подряд)."""

    def __init__(self, transport_factory: Callable[[], Transport], on_message: Callable[[P.Message], None],
                 schedule: Callable[[float, Callable[[], None]], None] | None = None,
                 clock: Callable[[], float] | None = None) -> None:
        import time
        self._factory = transport_factory
        self._on_message = on_message
        self._schedule = schedule or (lambda delay, fn: threading.Timer(delay, fn).start())
        self._clock = clock or time.monotonic
        self._t: Transport | None = None
        self.state = "stopped"
        self.ready_info: dict[str, Any] = {}
        self._queue: list[bytes] = []
        self._crashes = 0
        self._ready_at = 0.0
        self._generation = 0
        self._want_running = False
        self._restart_requested = False

    # ------------------------------------------------------------------ управление
    @property
    def ready(self) -> bool:
        return self.state == "ready"

    @property
    def active(self) -> bool:
        return self.state in ("starting", "ready")

    def start(self) -> None:
        self._want_running = True
        if self.active:
            return
        self._spawn()

    def _spawn(self) -> None:
        self._generation += 1
        gen = self._generation
        self.state = "starting"
        self._t = self._factory()
        try:
            self._t.start(lambda line: self._line(gen, line), lambda code: self._exited(gen, code))
        except OSError as exc:
            log.exception("voice-worker не запустился")
            self.state = "stopped"
            self._want_running = False
            self._on_message(P.Message(P.WORKER_ERROR, {"code": "worker_start_failed", "message": str(exc),
                                                         "fatal": True}))

    def restart(self) -> None:
        """Reload voices in a fresh process once the current worker releases its devices."""
        transport = self._t
        if not self.ready or transport is None:
            return
        self._restart_requested = True
        self.state = "starting"
        self.ready_info.clear()
        transport.write(P.Message(P.WORKER_SHUTDOWN).encode())
        transport.stop(2.0)

    def stop(self, grace_seconds: float = 2.0) -> None:
        """Корректная остановка: просим выйти (worker.shutdown), затем закрываем канал и при необходимости убиваем."""
        self._want_running = False
        self._restart_requested = False
        t, self._t = self._t, None
        self._generation += 1                       # события старого процесса больше не доставляются
        self.state = "stopped"
        self._queue.clear()
        if t is not None:
            try:
                t.write(P.Message(P.WORKER_SHUTDOWN).encode())
            except Exception:                        # noqa: BLE001
                pass
            t.stop(grace_seconds)

    def send(self, type_: str, **payload: Any) -> bool:
        data = P.Message(type_, payload).encode()
        if self.state == "ready" and self._t is not None:
            return self._t.write(data) is not False
        if self.state == "starting" and len(self._queue) < MAX_QUEUED:
            self._queue.append(data)
            return True
        return False

    # ------------------------------------------------------------------ события транспорта
    def _line(self, gen: int, line: bytes) -> None:
        if gen != self._generation or self._restart_requested:
            return
        try:
            msg = P.decode(line)
        except (ValueError, UnicodeDecodeError):
            log.warning("voice-worker: нечитаемая строка проигнорирована")
            return
        if msg.type == P.WORKER_READY:
            self.state = "ready"
            self._ready_at = self._clock()
            self.ready_info = dict(msg.payload)
            if self._t is not None:
                for data in self._queue:
                    self._t.write(data)
            self._queue.clear()
        self._on_message(msg)

    def _exited(self, gen: int, code: int | None) -> None:
        if gen != self._generation:
            return                                   # плановая остановка или уже перезапущенный процесс
        was_stable = self.state == "ready" and self._clock() - self._ready_at >= STABLE_SECONDS
        self.state = "stopped"
        self._t = None
        if self._restart_requested:
            self._restart_requested = False
            self._crashes = 0
            if self._want_running:
                self._spawn()
            return
        if was_stable:
            self._crashes = 0
        if not self._want_running:
            return
        self._crashes += 1
        if self._crashes > len(RESTART_BACKOFF):
            self._want_running = False
            self._on_message(P.Message(P.WORKER_ERROR, {"code": "worker_failed", "fatal": True,
                                                         "message": f"voice-worker exited with code {code}"}))
            return
        delay = RESTART_BACKOFF[self._crashes - 1]
        self._on_message(P.Message(P.WORKER_ERROR, {"code": "worker_crashed", "fatal": False, "restart_in": delay,
                                                     "message": f"voice-worker exited with code {code}"}))
        my_gen = self._generation
        self._schedule(delay, lambda: self._restart(my_gen))

    def _restart(self, gen: int) -> None:
        if self._want_running and gen == self._generation and not self.active:
            self._spawn()
