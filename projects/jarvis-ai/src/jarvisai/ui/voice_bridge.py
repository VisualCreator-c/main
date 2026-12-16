"""Qt-часть голоса: транспорт QProcess, переправка вызовов из потоков в главный поток, адаптер UiPort.

Логика — в voice/controller.py (без Qt); здесь только то, что требует Qt.
Проверялось на заглушке Qt; на настоящем PySide6/Windows не запускалось (см. docs/WINDOWS_VOICE_CHECK.md).
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from jarvisai.core.executor import ConfirmationRequest
from jarvisai.core.types import AssistantState
from jarvisai.voice.hotkey import HotkeyStatus

log = logging.getLogger(__name__)
CREATE_NO_WINDOW = 0x08000000


class MainThreadPoster(QObject):
    """`post(fn)` можно вызывать из любого потока: fn выполнится в потоке, где живёт объект (главном)."""

    _call = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._call.connect(self._run)

    def post(self, fn: Callable[[], None]) -> None:
        self._call.emit(fn)

    @staticmethod
    def _run(fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:
            log.exception("posted call failed")


def qt_schedule(delay: float, fn: Callable[[], None]) -> None:
    QTimer.singleShot(max(0, int(delay * 1000)), fn)


class QProcessTransport:
    """Транспорт воркера на QProcess: чтение без потоков (сигналы в главном потоке)."""

    def __init__(self, command: list[str], parent: QObject | None = None) -> None:
        self._cmd = command
        self._parent = parent
        self._proc: QProcess | None = None
        self._buf = b""
        self._on_line: Callable[[bytes], None] = lambda b: None
        self._on_exit: Callable[[int | None], None] = lambda c: None
        self._exit_sent = False

    def start(self, on_line, on_exit) -> None:
        self._on_line, self._on_exit = on_line, on_exit
        proc = QProcess(self._parent)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUTF8", "1")
        env.insert("PYTHONUNBUFFERED", "1")
        proc.setProcessEnvironment(env)
        proc.setProgram(self._cmd[0])
        proc.setArguments(self._cmd[1:])
        try:                                         # без чёрного окна консоли (API Windows-версии Qt; не проверено)
            def modify(args) -> None:
                args.flags |= CREATE_NO_WINDOW
            proc.setCreateProcessArgumentsModifier(modify)
        except Exception:                            # noqa: BLE001 — на другой версии/ОС метода может не быть
            log.debug("CreateProcessArgumentsModifier unavailable", exc_info=True)
        proc.readyReadStandardOutput.connect(self._read_out)
        proc.readyReadStandardError.connect(self._read_err)
        proc.finished.connect(self._finished)
        proc.errorOccurred.connect(self._error)
        self._proc = proc
        proc.start()

    def _read_out(self) -> None:
        if self._proc is None:
            return
        self._buf += bytes(self._proc.readAllStandardOutput().data())
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            if line.strip():
                self._on_line(line + b"\n")

    def _read_err(self) -> None:
        if self._proc is None:
            return
        text = bytes(self._proc.readAllStandardError().data()).decode("utf-8", "replace").strip()
        if text:
            log.info("voice-worker: %s", text)

    def _finished(self, code: int, status: Any) -> None:
        self._emit_exit(int(code))

    def _error(self, err: Any) -> None:
        if self._proc is not None and self._proc.state() == QProcess.ProcessState.NotRunning:
            self._emit_exit(None)                    # не запустился: finished не придёт

    def _emit_exit(self, code: int | None) -> None:
        if not self._exit_sent:
            self._exit_sent = True
            proc, self._proc = self._proc, None
            if proc is not None:
                proc.deleteLater()
            self._on_exit(code)

    def write(self, data: bytes) -> bool:
        proc = self._proc
        return (proc is not None and proc.state() == QProcess.ProcessState.Running
                and proc.write(data) == len(data))

    def running(self) -> bool:
        return self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning

    def stop(self, grace_seconds: float) -> None:
        """Без блокировки интерфейса: закрываем stdin (воркер выходит по EOF), через grace — убиваем."""
        proc = self._proc
        if proc is None:
            return
        proc.closeWriteChannel()

        def kill_if_alive() -> None:
            if self._proc is proc and proc.state() != QProcess.ProcessState.NotRunning:
                proc.kill()

        QTimer.singleShot(int(grace_seconds * 1000), kill_if_alive)

    def finish_blocking(self, timeout_ms: int = 1500) -> None:
        """При выходе из приложения: дождаться завершения воркера, иначе убить."""
        proc = self._proc
        if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
            if not proc.waitForFinished(timeout_ms):
                proc.kill()
                proc.waitForFinished(500)


class WindowVoiceUi:
    """Реализация UiPort поверх MainWindow."""

    def __init__(self, window: Any) -> None:
        self._w = window

    def set_assistant_state(self, state: AssistantState) -> None:
        self._w.set_assistant_state(state)

    def set_voice_phase(self, phase) -> None:
        self._w.set_voice_phase(phase)

    def set_level(self, level: float | None) -> None:
        self._w.set_level(level)

    def show_transcript(self, text: str, final: bool) -> None:
        self._w.home.show_transcript(text, final)

    def show_reply(self, text: str) -> None:
        self._w.home.show_reply(text)

    def show_private_preview(self, text: str) -> None:
        self._w.show_private_command_preview(text)

    def show_notice(self, text: str) -> None:
        self._w.home.show_notice(text, 6.0)

    def set_voice_status(self, key: str) -> None:
        self._w.set_voice_status(key)

    def show_confirmation(self, req: ConfirmationRequest, voice_possible: bool) -> None:
        self._w.show_confirmation(req, voice_possible)

    def close_confirmation(self) -> None:
        self._w.close_confirmation()

    def set_voice_devices(self, payload: dict[str, Any]) -> None:
        self._w.settings_page.set_voice_devices(payload)

    def set_hotkey_status(self, status: HotkeyStatus) -> None:
        self._w.settings_page.set_hotkey_status(status)

    def mic_test_progress(self, text: str) -> None:
        self._w.settings_page.mic_test_progress(text)

    def mic_test_done(self, text: str, peak: float, reason: str) -> None:
        self._w.settings_page.mic_test_done(text, peak, reason)
