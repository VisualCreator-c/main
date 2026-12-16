"""Optional first-launch setup. Reuses the existing model and voice controls."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from jarvisai.models.suitability import GIB
from jarvisai.ui.widgets import ScrollSafeComboBox
from jarvisai.voice.phase import VoicePhase


class SetupDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self._w = window
        self._t = window._tr.t
        self._model_id = ""
        self._wake_seen = False
        self._output_test = False
        self.setWindowTitle(self._t("setup.title"))
        self.resize(550, 340)

        layout = QVBoxLayout(self)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)

        intro = self._page("setup.welcome")
        intro.addWidget(self._label("setup.offline"))
        intro.addStretch(1)

        model = self._page("setup.model")
        self.hardware = self._label("setup.hardware_pending")
        self.model_choice = ScrollSafeComboBox()
        self.model_choice.setAccessibleName(self._t("setup.model"))
        self.model_choice.setEnabled(False)
        self.model_choice.activated.connect(lambda _: self._refresh())
        model.addWidget(self.hardware)
        model.addWidget(self.model_choice)
        self.download = self._button(model, "setup.download", self._download)
        self.progress_status = self._label()
        model.addWidget(self.progress_status)
        self.eco = self._button(model, "setup.eco", self._enable_eco)
        model.addStretch(1)

        voice = self._page("setup.audio")
        self.mic = self._device_row(voice, "settings.voice.mic", window.settings_page._mic)
        self.output = self._device_row(voice, "settings.voice.output", window.settings_page._out)
        self.level = QProgressBar()
        self.level.setRange(0, 100)
        self.level.setFormat(self._t("setup.level"))
        voice.addWidget(self.level)
        actions = QHBoxLayout()
        voice.addLayout(actions)
        self._button(actions, "settings.voice.test_mic", window.settings_page._begin_mic_test)
        self._button(actions, "setup.test_output", self._test_output)
        self._button(actions, "settings.voice.refresh", window.settings_page.voice_refresh.emit)
        self.audio_status = self._label()
        self.wake_status = self._label("setup.wake_try")
        voice.addWidget(self.audio_status)
        voice.addWidget(self.wake_status)
        voice.addStretch(1)

        flow = QHBoxLayout()
        layout.addLayout(flow)
        self._button(flow, "setup.skip", self.reject)
        flow.addStretch(1)
        self.back = self._button(flow, "setup.back", lambda: self.pages.setCurrentIndex(self.pages.currentIndex() - 1))
        self.next_button = self._button(flow, "setup.next", self._next)
        self.pages.currentChanged.connect(self._changed)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self.finished.connect(self._timer.stop)
        self._timer.start(250)
        self._changed(0)
        if not window.chat._catalog_rows:
            window.chat._refresh_catalog()

    def _label(self, key: str = "") -> QLabel:
        label = QLabel(self._t(key) if key else "")
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def _page(self, title: str) -> QVBoxLayout:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        heading = self._label(title)
        font = heading.font()
        font.setPointSize(17)
        font.setBold(True)
        heading.setFont(font)
        layout.addWidget(heading)
        self.pages.addWidget(panel)
        return layout

    def _button(self, layout, key: str, action) -> QPushButton:
        button = QPushButton(self._t(key))
        button.clicked.connect(action)
        layout.addWidget(button)
        return button

    def _device_row(self, layout, label, source):
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addWidget(self._label(label))
        choice = ScrollSafeComboBox()
        choice.activated.connect(lambda index: source.setCurrentIndex(source.findData(choice.itemData(index))))
        row.addWidget(choice, 1)
        return choice

    @staticmethod
    def _sync_devices(choice, source):
        items = [(source.itemText(i), source.itemData(i)) for i in range(source.count())]
        if items != [(choice.itemText(i), choice.itemData(i)) for i in range(choice.count())]:
            choice.clear()
            for label, value in items:
                choice.addItem(label, value)
        choice.setCurrentIndex(source.currentIndex())

    def _download(self):
        self._w.chat.download_setup_model(self._model_id)

    def _enable_eco(self):
        self._w.settings_page.eco_box.setChecked(True)
        self.eco.setEnabled(False)

    def _test_output(self):
        if self._w.voice is not None:
            self._w.voice.test_speech()
            self._output_test = True

    def on_voice_phase(self, phase: VoicePhase) -> None:
        if self.pages.currentIndex() == 2 and phase in (VoicePhase.WAKE_ACK_PROCESSING, VoicePhase.ACK_SPEAKING):
            self._wake_seen = True
            self.wake_status.setText(self._t("setup.wake_ok"))

    def _next(self):
        index = self.pages.currentIndex()
        if index + 1 == self.pages.count():
            self.accept()
        else:
            self.pages.setCurrentIndex(index + 1)

    def _changed(self, index):
        self.back.setEnabled(index > 0)
        self.next_button.setText(self._t("setup.finish" if index + 1 == self.pages.count() else "setup.next"))
        self._refresh()

    def _refresh(self):
        window = self._w
        if self.pages.currentIndex() == 1:
            rows = window.chat._catalog_rows
            if rows:
                profile = window.local_models.machine_profile()
                hardware = profile.hardware
                ram = hardware.ram_total
                gpu = hardware.primary_gpu
                self.hardware.setText(self._t("setup.hardware").format(
                    ram=f"{ram / GIB:.1f}" if ram else "—",
                    gpu=gpu.name if gpu else self._t("setup.gpu_unknown"),
                ))
                options = [(f'{row["title"]} · {row["size"]}', row["id"]) for row in rows if not row.get("locked")]
                choice = self.model_choice
                if options != [(choice.itemText(i), choice.itemData(i)) for i in range(choice.count())]:
                    selected = choice.currentData() or window.chat._settings.model_id
                    choice.clear()
                    for label, model_id in options:
                        choice.addItem(label, model_id)
                    choice.setCurrentIndex(max(0, choice.findData(selected)))
                self._model_id = choice.currentData() or ""
                choice.setEnabled(bool(options) and not window.chat.is_busy())
                row = next((row for row in rows if row["id"] == self._model_id), None)
                self.download.setText(self._t("chat.model.installed" if row and row["installed"] else "setup.download"))
                self.download.setEnabled(bool(row and not row["installed"] and not window.chat.is_busy()))
                self.eco.setVisible(ram is None or ram <= 8 * GIB)
                self.eco.setEnabled(not window._settings.performance.eco_mode)
            else:
                self.model_choice.setEnabled(False)
                self.download.setEnabled(False)
            self.progress_status.setText(window.chat._status.text() if not window.chat._status.isHidden() else "")
        elif self.pages.currentIndex() == 2:
            settings = window.settings_page
            self._sync_devices(self.mic, settings._mic)
            self._sync_devices(self.output, settings._out)
            self.level.setValue(round(max(0, min(1, window._level)) * 100))
            ready = window.voice is not None and window.voice.client.ready
            message = settings._test_label.text()
            if not ready:
                message = self._t("settings.voice.test_failed")
            elif self._output_test and not message:
                message = self._t("setup.output_check")
            self.audio_status.setText(message)
            if not self._wake_seen:
                enabled = (window._settings.general.voice_control_enabled and
                           window._settings.voice.wake_word_enabled)
                self.wake_status.setText(self._t("setup.wake_try" if enabled else "setup.wake_disabled"))
