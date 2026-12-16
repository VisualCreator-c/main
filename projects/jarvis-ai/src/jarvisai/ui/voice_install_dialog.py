"""Voice installation from Settings. The subprocess owns all downloading and setup."""
from __future__ import annotations

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QProcess, QTimer, Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout

from jarvisai.settings.paths import installation_dir
from jarvisai.ui.widgets import ui_font


class VoiceInstallDialog(QDialog):
    def __init__(self, parent, tr, name: str, arguments: list[str]) -> None:
        super().__init__(parent)
        self._tr = tr
        self._arguments = arguments
        self.installed = False
        self._temp = TemporaryDirectory(prefix="jarvis-voice-install-")
        self._log = Path(self._temp.name) / "install.log"
        self._last_output = ""
        self.setWindowTitle(tr.t("settings.voice.neural_setup"))
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(640, 420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        title = QLabel(name)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setFont(ui_font(20, bold=True))
        layout.addWidget(title)
        self._status = QLabel(tr.t("settings.voice.install_note"))
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                             Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self._status.setWordWrap(True)
        layout.addWidget(self._status)
        self._progress = QProgressBar()
        self._progress.setRange(0, 0)
        self._progress.setTextVisible(False)
        self._progress.hide()
        layout.addWidget(self._progress)
        self._details = QPlainTextEdit()
        self._details.setReadOnly(True)
        self._details.setPlaceholderText(tr.t("settings.voice.install_log"))
        layout.addWidget(self._details, 1)
        self._help = QLabel(tr.t("settings.voice.install_python_link"))
        self._help.setOpenExternalLinks(True)
        self._help.setWordWrap(True)
        self._help.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self._help.hide()
        layout.addWidget(self._help)

        footer = QHBoxLayout()
        footer.addStretch()
        self._close = QPushButton(tr.t("settings.voice.install_close"))
        self._close.clicked.connect(self.reject)
        footer.addWidget(self._close)
        self._install = QPushButton(tr.t("settings.voice.install_start"))
        self._install.setObjectName("primary")
        self._install.clicked.connect(self._start)
        footer.addWidget(self._install)
        layout.addLayout(footer)

        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._process.finished.connect(self._finish)
        self._process.errorOccurred.connect(self._launch_error)
        self._poll = QTimer(self)
        self._poll.setInterval(350)
        self._poll.timeout.connect(self._read_log)

    def _start(self) -> None:
        t = self._tr.t
        self._install.setEnabled(False)
        self._close.setEnabled(False)
        self._help.hide()
        self._details.clear()
        self._last_output = ""
        self._log.unlink(missing_ok=True)
        self._status.setText(t("settings.voice.install_working"))
        self._progress.show()
        if getattr(sys, "frozen", False):
            command = ["--setup-voices"]
        else:
            command = [str(installation_dir() / "scripts" / "setup_neural_voices.py")]
        self._poll.start()
        self._process.start(sys.executable, [*command, *self._arguments, "--install-python", "--log-file", str(self._log)])

    def _read_log(self) -> None:
        try:
            with self._log.open("rb") as stream:
                stream.seek(max(0, self._log.stat().st_size - 64_000))
                output = stream.read(64_000).decode("utf-8", errors="replace")
        except OSError:
            return
        if output != self._last_output:
            cursor = self._details.textCursor()
            selecting = cursor.hasSelection() and output.startswith(self._last_output)
            anchor, end = cursor.anchor(), cursor.position()
            scroll = self._details.verticalScrollBar()
            position = scroll.value()
            self._last_output = output
            self._details.setPlainText(output)
            if selecting:
                selection = self._details.textCursor()
                selection.setPosition(anchor)
                selection.setPosition(end, selection.MoveMode.KeepAnchor)
                self._details.setTextCursor(selection)
                scroll.setValue(position)
            else:
                scroll.setValue(scroll.maximum())

    def _launch_error(self, error) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._details.setPlainText(self._process.errorString())
            self._finish(-1, QProcess.ExitStatus.CrashExit)

    def _finish(self, code, status) -> None:
        self._poll.stop()
        self._read_log()
        if not self._last_output:
            process_output = bytes(self._process.readAll()).decode("utf-8", errors="replace")
            if process_output:
                self._details.setPlainText(process_output)
        self.installed = code == 0 and status == QProcess.ExitStatus.NormalExit
        self._progress.hide()
        self._close.setEnabled(True)
        self._install.setEnabled(not self.installed)
        self._status.setText(self._tr.t("settings.voice.install_done" if self.installed else "settings.voice.install_failed"))
        self._help.setVisible(not self.installed)

    def reject(self) -> None:
        if self._process.state() == QProcess.ProcessState.NotRunning:
            super().reject()

    def exec(self) -> int:
        try:
            return super().exec()
        finally:
            self._temp.cleanup()
