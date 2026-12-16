"""Выполнение команд Jarvis Core в отдельном потоке: UI не блокируется, ядро по-прежнему блокирующее.

`JarvisCore.handle` синхронный и может долго ждать подтверждения. Раннер — очередь + один поток;
ответ возвращается через внедрённую функцию `post` (в приложении — сигнал Qt в главный поток).
"""
from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass
from time import monotonic
from typing import Callable

from jarvisai.agent.core import CoreReply, JarvisCore
from jarvisai.agent.nlu.normalize import detect_lang
from jarvisai.agent.responder import Responder
from jarvisai.core.types import AssistantState

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _WorkflowJob:
    workflow_id: str
    start_line: int


class CoreRunner:
    def __init__(self, core: JarvisCore, post: Callable[[Callable[[], None]], None],
                 cancel_confirmation: Callable[[], None] | None = None) -> None:
        self._core = core
        self._post = post
        self._cancel_confirmation = cancel_confirmation
        self._ticket_lock = threading.Lock()
        self._active_ticket: threading.Event | None = None
        self._q: queue.Queue[tuple[str | _WorkflowJob, Callable[[CoreReply], None],
                                  bool, float, threading.Event | None] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="jarvis-core", daemon=True)
        self._thread.start()

    def submit(self, text: str, on_reply: Callable[[CoreReply], None]) -> threading.Event | None:
        service = getattr(self._core, "workflows", None)
        workflow = service is not None and service.is_run_request(text)
        if workflow and not service.reserve():
            self._post(lambda: on_reply(CoreReply("Сценарий уже запущен или ожидает запуска.", ok=False)))
            return
        ticket = threading.Event()
        self._q.put((text, on_reply, workflow, monotonic(), ticket))
        return ticket

    def cancel(self, ticket: threading.Event) -> None:
        ticket.set()
        with self._ticket_lock:
            if self._active_ticket is ticket and self._cancel_confirmation is not None:
                self._cancel_confirmation()

    def submit_workflow(self, workflow_id: str, on_reply: Callable[[CoreReply], None],
                        *, start_line: int = 1) -> None:
        """Queue a UI-selected workflow by ID, not by its possibly ambiguous name."""
        service = getattr(self._core, "workflows", None)
        if service is None:
            self._post(lambda: on_reply(CoreReply("Автоматизация недоступна.", ok=False)))
            return
        if not service.reserve():
            self._post(lambda: on_reply(CoreReply("Сценарий уже запущен или ожидает запуска.", ok=False)))
            return
        self._q.put((_WorkflowJob(workflow_id, start_line), on_reply, True, monotonic(), None))

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                return
            text, cb, workflow, queued, ticket = item
            started = monotonic()
            with self._ticket_lock:
                self._active_ticket = ticket
            try:
                if isinstance(text, _WorkflowJob):
                    reply = self._core.run_saved_workflow(text.workflow_id, text.start_line)
                else:
                    reply = self._core.handle(text, cancel_event=ticket)
            except Exception:
                log.exception("Core worker job failed")
                lang = detect_lang(text) if isinstance(text, str) else "ru"
                reply = CoreReply(Responder().say("error", lang), AssistantState.ERROR, False)
            finally:
                with self._ticket_lock:
                    self._active_ticket = None
                if workflow:
                    self._core.workflows.release()
            log.info("command timing: queue_ms=%.0f core_ms=%.0f ok=%s",
                     (started - queued) * 1000, (monotonic() - started) * 1000, reply.ok)
            self._post(lambda r=reply, f=cb: f(r))

    def shutdown(self) -> None:
        service = getattr(self._core, "workflows", None)
        if service is not None:
            service.cancel()
        self._q.put(None)
        self._thread.join(timeout=2.0)
