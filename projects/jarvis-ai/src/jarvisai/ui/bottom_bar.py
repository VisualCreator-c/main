"""Нижняя панель: статус ассистента слева; громкость ответов, уровень микрофона и журнал справа."""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSlider, QWidget

from jarvisai.core.types import AssistantState
from jarvisai.ui import theme
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import IconButton, LevelMeter, StatusLed, ui_font


class BottomBar(QWidget):
    volume_changed = Signal(float)   # 0..1
    log_requested = Signal()

    def __init__(self, tr: QtTranslator, volume: float, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._state = AssistantState.IDLE
        self._demo = False
        self._voice_status = ""           # ключ статуса голоса от контроллера; пусто — голос не подключён
        self._volume = volume
        self._volume_before_mute = volume if volume > 0 else 0.8
        self.setFixedHeight(64)
        self.led = StatusLed()
        self._status = QLabel()
        self._status.setFont(ui_font(14))
        self._vol_btn = IconButton("volume", theme.ICON_BLUE, 22)
        self._vol_btn.clicked.connect(self._toggle_mute)
        self._slider = QSlider(Qt.Orientation.Horizontal)
        self._slider.setRange(0, 100)
        self._slider.setFixedWidth(150)
        self._slider.setValue(int(round(volume * 100)))
        self._slider.valueChanged.connect(self._on_slider)
        self._vol_text = QLabel()
        self._vol_text.setFont(ui_font(12, bold=True))
        self._vol_text.setFixedWidth(42)
        self._vol_text.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._vol_text.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
        self._vol_text.setText(f"{int(round(volume * 100))}%")
        self.meter = LevelMeter()
        self._log_btn = IconButton("list", theme.ICON_BLUE, 24)
        self._log_btn.clicked.connect(self.log_requested)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(26, 6, 22, 10)
        lay.setSpacing(12)
        lay.addWidget(self.led)
        lay.addWidget(self._status)
        lay.addStretch(1)
        lay.addWidget(self.meter)
        lay.addSpacing(14)
        lay.addWidget(self._vol_btn)
        lay.addWidget(self._slider)
        lay.addWidget(self._vol_text)
        lay.addWidget(self._log_btn)
        self._refresh_icon(volume)
        self.retranslate()

    def set_assistant_state(self, state: AssistantState, demo: bool = False) -> None:
        self._state, self._demo = state, demo
        self.led.set_assistant_state(state)
        self.retranslate()

    def set_voice_status(self, key: str) -> None:
        """starting | waiting | ready | off | listening | error.<код> — показывается в ожидании."""
        if key != self._voice_status:
            self._voice_status = key
            self.retranslate()

    def _voice_text(self) -> str:
        t = self._tr.t
        key = self._voice_status
        if not key:
            return t("status.idle.voice_off")
        if key.startswith("error."):
            return t(f"voice.err.{key[6:]}")
        return t(f"status.voice.{key}")

    def set_volume(self, volume: float) -> None:
        with QSignalBlocker(self._slider):
            self._slider.setValue(int(round(volume * 100)))
        self._sync_volume(self._slider.value())

    def _on_slider(self, v: int) -> None:
        self._sync_volume(v)
        self.volume_changed.emit(self._volume)

    def _sync_volume(self, v: int) -> None:
        self._volume = v / 100.0
        self._vol_text.setText(f"{v}%")
        if v > 0:
            self._volume_before_mute = self._volume
        self._refresh_icon(self._volume)

    def _toggle_mute(self) -> None:
        self._slider.setValue(0 if self._slider.value() > 0 else int(round(self._volume_before_mute * 100)))

    def _refresh_icon(self, volume: float) -> None:
        self._vol_btn.set_icon("volume_off" if volume <= 0.0 else "volume")

    def retranslate(self) -> None:
        t = self._tr.t
        if self._state == AssistantState.IDLE:
            text = f"{t('status.idle')} · {self._voice_text()}"
        else:
            text = t(f"status.{self._state.value}")
        self._status.setText((t("status.demo") + " · " if self._demo else "") + text)
        self._vol_btn.setToolTip(t("bottom.volume"))
        self._slider.setToolTip(t("bottom.volume"))
        self.meter.setToolTip(t("bottom.level"))
        self._log_btn.setToolTip(t("bottom.log"))
