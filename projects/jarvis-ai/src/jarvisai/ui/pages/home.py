"""Главный экран: заголовок, сфера, кнопка активации, панель ресурсов."""
from __future__ import annotations

from html import escape

from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from jarvisai.core.types import AssistantState
from jarvisai.system.monitor import ResourceSnapshot
from jarvisai.ui import theme
from jarvisai.ui.animations.engine import AnimationEngine
from jarvisai.ui.animations.sphere_widget import SphereWidget
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.resource_panel import ResourcePanel
from jarvisai.ui.voice_visuals import phase_text_keys
from jarvisai.ui.widgets import MicButton, ui_font
from jarvisai.voice.phase import VoicePhase


class _HomeTitle(QLabel):
    """Mirrored tapered strokes fit the space beside the centered title."""
    def paintEvent(self, event):
        super().paintEvent(event)
        edge = (self.width() - self.fontMetrics().horizontalAdvance(self.text())) / 2 - 12
        length = min(edge - 3, self.fontMetrics().height() * 1.5)
        if length < 5:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = self.palette().link().color()
        fade = QColor(color)
        fade.setAlpha(18)
        gradient = QLinearGradient(edge - length, 0, edge, 0)
        gradient.setColorAt(0, fade)
        gradient.setColorAt(1, color)
        painter.setPen(QPen(gradient, 2))
        y = self.height() / 2
        path = QPainterPath()
        path.moveTo(edge - length, y + 3)
        path.cubicTo(edge - length * .45, y + 3, edge - length * .34, y - 4, edge, y - 4)
        painter.drawPath(path)
        painter.translate(self.width(), 0)
        painter.scale(-1, 1)
        painter.drawPath(path)
        painter.end()


class _VoiceLine(QLabel):
    def __init__(self, role: QPalette.ColorRole) -> None:
        super().__init__()
        self._role = role
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text)
        self.setToolTip(f"<qt>{escape(text).replace(chr(10), '<br>')}</qt>" if text else "")

    def paintEvent(self, event) -> None:  # noqa: N802
        if self.text():
            painter = QPainter(self)
            painter.setPen(self.palette().color(self._role))
            area = self.rect().adjusted(6, 0, -6, 0)
            line = " ".join(self.text().split())
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter,
                             self.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, area.width()))
            painter.end()


class HomePage(QWidget):
    mic_clicked = Signal()

    def __init__(self, engine: AnimationEngine, tr: QtTranslator, panel_opacity: float,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._state = AssistantState.IDLE
        self._phase = VoicePhase.STANDBY
        self._compact = False
        self._notice = ""
        self._idle_hint_key = "mic.hint"
        self.title = _HomeTitle("JarvisAI")
        self.title.setFont(ui_font(44, bold=True))
        self.title.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.subtitle = QLabel()
        self.subtitle.setFont(ui_font(16))
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.subtitle.setStyleSheet(f"color: {theme.text_color(theme.MUTED)};")
        self.sphere = SphereWidget(engine)
        self.sphere.setMinimumHeight(64)
        self.mic = MicButton()
        self.mic.clicked.connect(self.mic_clicked)
        self.notice = _VoiceLine(QPalette.ColorRole.Link)
        self.notice.setFont(ui_font(13))
        self.notice.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.notice.setFixedHeight(22)
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.timeout.connect(lambda: self.notice.setText(""))
        # распознанная фраза (частичная — курсивом, итоговая — обычным) и ответ ассистента
        self.transcript = _VoiceLine(QPalette.ColorRole.WindowText)
        self.transcript.setFont(ui_font(15, italic=True))
        self.transcript.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.transcript.setFixedHeight(26)
        self.reply = _VoiceLine(QPalette.ColorRole.Link)
        self.reply.setFont(ui_font(14, bold=True))
        self.reply.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.reply.setFixedHeight(24)
        self._text_timer = QTimer(self)
        self._text_timer.setSingleShot(True)
        self._text_timer.timeout.connect(self._clear_texts)
        lay = QVBoxLayout(self)
        self._lay = lay
        lay.setContentsMargins(20, 6, 20, 4)
        lay.setSpacing(0)
        self.resources = ResourcePanel(tr, panel_opacity, self)
        self._header = QWidget(self)
        self._header_grid = QGridLayout(self._header)
        self._header_grid.setContentsMargins(0, 0, 0, 8)
        self._header_grid.setHorizontalSpacing(16)
        self._header_grid.setVerticalSpacing(4)
        self._header_wide = None
        lay.addWidget(self._header)
        self._place_resources()
        lay.addWidget(self.sphere, 1)
        lay.addWidget(self.mic, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.transcript)
        lay.addWidget(self.reply)
        lay.addWidget(self.notice)
        self.retranslate()

    def set_compact(self, compact: bool) -> None:
        """Размер заголовка для колонки; полная панель ресурсов размещается компоновщиком."""
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        self.title.setFont(ui_font(34 if compact else 44, bold=True))
        self.subtitle.setFont(ui_font(14 if compact else 16))
        self._lay.setContentsMargins(12 if compact else 20, 6,
                                     12 if compact else 20, 4)
        self._place_resources()
        self.update()

    def _place_resources(self) -> None:
        wide = self.width() >= 1050 and self.height() >= 610
        if wide == self._header_wide:
            return
        self._header_wide = wide
        grid = self._header_grid
        for widget in (self.title, self.subtitle, self.resources):
            grid.removeWidget(widget)
        self.resources.set_compact(not wide)
        if wide:
            grid.addWidget(self.title, 0, 1, Qt.AlignmentFlag.AlignBottom)
            grid.addWidget(self.subtitle, 1, 1, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(self.resources, 0, 2, 2, 1, Qt.AlignmentFlag.AlignRight)
        else:
            grid.addWidget(self.title, 0, 0, 1, 2)
            grid.addWidget(self.subtitle, 1, 0, 1, 2)
            grid.addWidget(self.resources, 2, 0, 1, 2, Qt.AlignmentFlag.AlignHCenter)
        # Qt skips spacing next to the empty left column. Mirror the right column plus its gutter.
        grid.setColumnMinimumWidth(0, self.resources.width() + grid.horizontalSpacing() if wide else 0)
        grid.setColumnStretch(0, 0 if wide else 1)
        grid.setColumnStretch(1, 1 if wide else 0)
        self._header.updateGeometry()
        self._lay.invalidate()
        self._lay.activate()
        grid.activate()

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._place_resources()
        super().resizeEvent(event)

    def set_assistant_state(self, state: AssistantState) -> None:
        self._state = state
        self.mic.set_assistant_state(state)
        self.retranslate()

    def set_voice_phase(self, phase: VoicePhase) -> None:
        """Фаза приходит от VoiceController; страница только показывает её (своей машины состояний нет)."""
        if phase == self._phase:
            return
        self._phase = phase
        self.mic.set_voice_phase(phase)
        self.retranslate()

    def set_level(self, level: float | None) -> None:
        self.mic.set_level(level)

    def show_notice(self, text: str, seconds: float = 4.0) -> None:
        self.notice.setText(text)
        self._notice_timer.start(int(seconds * 1000))

    def show_transcript(self, text: str, final: bool) -> None:
        """Распознанный текст: частичный результат — курсивом, итоговый — обычным шрифтом."""
        self.transcript.setFont(ui_font(15, italic=not final))
        self.transcript.setText(f"«{text}»" if text else "")
        if final:
            self.reply.setText("")
            self._text_timer.start(9000)

    def show_reply(self, text: str) -> None:
        self.reply.setText(text)
        self._text_timer.start(9000)

    def _clear_texts(self) -> None:
        self.transcript.setText("")
        self.reply.setText("")

    def set_idle_hint(self, key: str) -> None:
        """Подсказка под кнопкой в ожидании: mic.hint | mic.hint.wake_off | mic.hint.voice_off."""
        if key != self._idle_hint_key:
            self._idle_hint_key = key
            self.retranslate()

    def update_resources(self, snap: ResourceSnapshot, fps: float | None) -> None:
        self.resources.update_snapshot(snap, fps)

    def retranslate(self) -> None:
        t = self._tr.t
        self.subtitle.setText(t("home.subtitle"))
        keys = phase_text_keys(self._phase)
        if keys is not None:
            hint = ("mic.stop.reply" if self._phase in (VoicePhase.COMMAND_PROCESSING, VoicePhase.RESPONSE_SPEAKING)
                    else keys[1])
            self.mic.set_texts(t(keys[0]), t(hint))
        elif self._state == AssistantState.IDLE:
            self.mic.set_texts(t("mic.start"), t(self._idle_hint_key))
        elif self._state == AssistantState.LISTENING:
            self.mic.set_texts(t("mic.stop"), t("mic.stop.hint"))
        else:
            self.mic.set_texts(t(f"status.{self._state.value}"), "")
        self.resources.retranslate()
