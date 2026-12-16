"""Базовые виджеты в едином стиле: кнопка микрофона, полоски ресурсов, индикаторы."""
from __future__ import annotations

import math

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QLineEdit, QPushButton, QSizePolicy, QSlider,
                               QStyle, QStyleOptionButton, QToolButton, QWidget)

from jarvisai.core.types import AssistantState
from jarvisai.ui import theme
from jarvisai.ui.icons import icon_pixmap, make_icon
from jarvisai.ui.voice_visuals import ButtonAnimation, animation_for
from jarvisai.voice.phase import VoicePhase

ALIGN_LEFT_VCENTER = int((Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter).value)
ALIGN_CENTER = int(Qt.AlignmentFlag.AlignCenter.value)


def ui_font(px: int, bold: bool = False, italic: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(theme.FONT_FAMILIES)
    f.setPointSizeF(px * 0.75)   # 96 DPI: 1 px = 0,75 pt; Qt сам масштабирует под DPI экрана
    f.setBold(bold)
    f.setItalic(italic)
    return f


class SwitchBox(QCheckBox):
    """Use native checkbox interaction and draw a position cue inside its indicator."""
    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        track = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        thumb_right = self.isChecked() != (self.layoutDirection() == Qt.LayoutDirection.RightToLeft)
        diameter = track.height() - 6
        x = track.x() + (track.width() - diameter - 3 if thumb_right else 3)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(*(theme.WHITE if self.isEnabled() else theme.MUTED)))
        painter.drawEllipse(QRectF(x, track.y() + 3, diameter, diameter))
        painter.end()


class ScrollSafeSlider(QSlider):
    """Pass wheel events to the surrounding scroll area."""
    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()


class ScrollSafeComboBox(QComboBox):
    """Keep scrolling the page from changing the selected value."""

    def __init__(self, parent=None, *, scroll_popup: bool = False) -> None:
        super().__init__(parent)
        self._scroll_popup = scroll_popup
        self._arrow = QVariantAnimation(self)
        self._arrow.setStartValue(0.0)
        self._arrow.setEndValue(180.0)
        self._arrow.setDuration(140)
        self._arrow.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._arrow.valueChanged.connect(self.update)
        self._watch_popup()

    def setView(self, view) -> None:
        super().setView(view)
        self._watch_popup()

    def _watch_popup(self) -> None:
        view = self.view()
        view.installEventFilter(self)
        view.viewport().installEventFilter(self)
        view.verticalScrollBar().installEventFilter(self)

    def _rotate_arrow(self, opened: bool) -> None:
        target = self._arrow.duration() if opened else 0
        if self._arrow.state() != QVariantAnimation.State.Running and self._arrow.currentTime() == target:
            return
        self._arrow.setDirection(QVariantAnimation.Direction.Forward if opened else QVariantAnimation.Direction.Backward)
        if self._arrow.state() != QVariantAnimation.State.Running:
            self._arrow.start()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not hasattr(self, "_arrow"):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.width() - 15, self.height() / 2)
        painter.rotate(self._arrow.currentValue() or 0.0)
        color = self.palette().windowText().color()
        painter.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        arrow = QPainterPath(QPointF(-4, -2))
        arrow.lineTo(0, 2)
        arrow.lineTo(4, -2)
        painter.drawPath(arrow)
        painter.end()

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event.type() in (QEvent.Type.Show, QEvent.Type.Hide) and watched is self.view():
            self._rotate_arrow(event.type() == QEvent.Type.Show)
        if event.type() == QEvent.Type.Wheel and not self._scroll_popup:
            return True
        return super().eventFilter(watched, event)


def style_send_button(button: QPushButton) -> None:
    button.setObjectName("primary")
    button.setFont(ui_font(13, bold=True))
    button.setMinimumSize(124, 42)
    button.setIcon(make_icon("send", QColor(*theme.CYAN_LIGHT), 18))
    button.setIconSize(QSize(18, 18))


class IconButton(QToolButton):
    """Плоская кнопка с нарисованной иконкой и подсветкой при наведении."""

    def __init__(self, icon_name: str, color: tuple[int, int, int] = theme.WHITE,
                 size: int = 22, hover_alpha: float = 0.18, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self._size = size
        self.setIcon(make_icon(icon_name, QColor(*color), size))
        self.setIconSize(QSize(size, size))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet(
            "QToolButton { background: transparent; border: none; border-radius: 8px; padding: 6px; }"
            f"QToolButton:hover, QToolButton:focus {{ background: {theme.css_rgba(theme.CYAN, hover_alpha)}; }}"
            f"QToolButton:disabled {{ background: transparent; }}")

    def set_icon(self, icon_name: str) -> None:
        self.setIcon(make_icon(icon_name, QColor(*self._color), self._size))


class MicButton(QPushButton):
    """Главная кнопка активации: неоновая рамка, наведение, нажатие и анимации фаз голосового диалога.

    Вид выбирает `voice_visuals.animation_for(phase, state)`; кадры приходят только из `tick()` (единый таймер
    главного окна), собственных таймеров у кнопки нет. На каждую смену фазы анимация перезапускается с нуля.
    """

    hovered = Signal()
    BARS = 5

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = AssistantState.IDLE
        self._phase = VoicePhase.STANDBY
        self._title = ""
        self._hint = ""
        self._hover = 0.0
        self._pulse = 0.0
        self._spin = 0.0
        self._anim_t = 0.0              # время текущей анимации (сбрасывается при смене фазы)
        self._level = 0.0               # целевой уровень микрофона 0..1
        self._level_smooth = 0.0
        self._pressed = False
        self.setFixedSize(360, 68)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(180)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_hover_value)

    # ---------- состояние ----------
    @property
    def visual(self) -> ButtonAnimation:
        return animation_for(self._phase, self._state)

    def set_texts(self, title: str, hint: str) -> None:
        self._title, self._hint = title, hint
        self.update()

    def set_assistant_state(self, state: AssistantState) -> None:
        if state != self._state:
            self._restart_animation()
        self._state = state
        self.update()

    def set_voice_phase(self, phase: VoicePhase) -> None:
        """Смена фазы: предыдущая анимация останавливается, новая стартует с нулевого времени."""
        if phase == self._phase:
            return
        self._phase = phase
        self._restart_animation()
        self.update()

    def set_level(self, level: float | None) -> None:
        self._level = 0.0 if level is None else max(0.0, min(1.0, float(level)))

    def _restart_animation(self) -> None:
        self._spin = 0.0
        self._anim_t = 0.0
        self._level_smooth = 0.0

    def tick(self, pulse: float, dt: float) -> None:
        """Вызывается аниматором: pulse — пульс сферы, dt — для вращения и огибающих."""
        self._pulse = pulse
        if self.visual is ButtonAnimation.CALM and self._hover <= 0.0:
            return                      # ожидание wake-word: кнопка не перерисовывается вовсе
        self._spin = (self._spin + dt * 5.0) % (2.0 * math.pi)
        self._anim_t += dt
        self._level_smooth += (self._level - self._level_smooth) * min(1.0, dt * 14.0)
        self.update()

    def _on_hover_value(self, v) -> None:
        self._hover = float(v)
        self.update()

    def _animate_hover(self, target: float) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(target)
        self._anim.start()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._animate_hover(1.0)
        self.hovered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._anim.stop()               # скрытая кнопка не держит анимацию наведения
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    # ---------- рисование ----------
    def _draw_processing_ring(self, p: QPainter, c: QPointF) -> None:
        """Сегментное кольцо: 8 дуг с «хвостом» яркости. Ничего общего ни с микрофоном, ни с орбитой команды."""
        rect = QRectF(c.x() - 12, c.y() - 12, 24, 24)
        head = -self._spin * 180.0 / math.pi
        for i in range(8):
            frac = (i + 1) / 8.0
            pen = QPen(QColor(*theme.CYAN_LIGHT, int(60 + 195 * frac)), 3.0)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            p.setPen(pen)
            p.drawArc(rect, int((head + i * 45.0) * 16), int(28 * 16))

    def _draw_speak_rings(self, p: QPainter, c: QPointF) -> None:
        """Подтверждение: два мягких кольца расходятся от значка (без столбиков — это не уровень микрофона)."""
        for k in (0.0, 0.5):
            t = (self._anim_t * 0.9 + k) % 1.0
            radius = 11.0 + 15.0 * t
            p.setPen(QPen(QColor(*theme.BLUE_BRIGHT, int(150 * (1.0 - t))), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, radius, radius)

    def _draw_bars(self, p: QPainter, rect: QRectF, real_level: bool) -> None:
        """Столбики справа: по настоящему уровню микрофона (слушаем) или по огибающей (говорим)."""
        n, w, gap = self.BARS, 5.0, 4.0
        x0 = rect.right() - 18 - n * (w + gap)
        color = QColor(*(theme.CYAN_LIGHT if real_level else theme.BLUE_BRIGHT), 225)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        for i in range(n):
            wobble = 0.55 + 0.45 * abs(math.sin(self._anim_t * (9.0 if real_level else 5.5) + i * 1.3))
            amp = self._level_smooth * wobble if real_level else 0.25 + 0.5 * wobble
            h = 5.0 + (rect.height() * 0.5) * max(0.0, min(1.0, amp))
            p.drawRoundedRect(QRectF(x0 + i * (w + gap), rect.center().y() - h / 2.0, w, h), 2.0, 2.0)

    def paintEvent(self, event) -> None:  # noqa: N802
        vis = self.visual
        st = self._state
        active = vis is not ButtonAnimation.CALM
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = 0.975 if self._pressed else 1.0
        p.translate(self.width() / 2.0, self.height() / 2.0)
        p.scale(scale, scale)
        p.translate(-self.width() / 2.0, -self.height() / 2.0)
        rect = QRectF(4, 4, self.width() - 8, self.height() - 8)
        accent = theme.ALERT if vis is ButtonAnimation.ERROR_FLASH else theme.CYAN
        # подготовка подтверждения — спокойнее слушания: свечение слабее и без пульса сферы
        pulse_gain = 0.0 if vis is ButtonAnimation.PROCESSING_RING else abs(self._pulse) * 6
        glow = 0.35 + 0.35 * max(self._hover, float(self.hasFocus())) + ((0.25 + 0.25 * pulse_gain) if active else 0.0)
        glow = min(glow, 1.0)
        # внешнее неоновое свечение — несколько полупрозрачных обводок
        for i in range(4, 0, -1):
            c = QColor(*accent, int(28 * glow * (5 - i) / 4))
            p.setPen(QPen(c, 3.0 * i))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect, 20, 20)
        p.setPen(QPen(QColor(*theme.mix(accent, theme.WHITE, 0.25 * self._hover),
                             int(150 + 105 * glow)), 1.8))
        fill = self.palette().button().color()
        fill.setAlpha(230)
        p.setBrush(fill)
        p.drawRoundedRect(rect, 20, 20)
        # значок слева
        icon_rect = QRectF(rect.left() + 20, rect.center().y() - 15, 30, 30)
        if vis is ButtonAnimation.COMMAND_ORBIT:
            pen = QPen(QColor(*theme.CYAN_LIGHT), 3.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawArc(icon_rect.adjusted(3, 3, -3, -3), int(-self._spin * 180 / math.pi * 16), 270 * 16)
        elif vis is ButtonAnimation.PROCESSING_RING:
            self._draw_processing_ring(p, icon_rect.center())
        else:
            name = {ButtonAnimation.LISTEN_WAVE: "stop", ButtonAnimation.SPEAK_PULSE: "volume",
                    ButtonAnimation.RESPONSE_WAVE: "volume", ButtonAnimation.ERROR_FLASH: "close"}.get(vis, "mic")
            if vis is ButtonAnimation.SPEAK_PULSE:
                self._draw_speak_rings(p, icon_rect.center())
            col = QColor(*theme.ALERT) if vis is ButtonAnimation.ERROR_FLASH else self.palette().windowText().color()
            p.drawPixmap(icon_rect.toRect(), icon_pixmap(name, 30, col))
        bars = vis in (ButtonAnimation.LISTEN_WAVE, ButtonAnimation.RESPONSE_WAVE)
        if bars:
            self._draw_bars(p, rect, real_level=vis is ButtonAnimation.LISTEN_WAVE)
        # тексты
        text_left = icon_rect.right() + 16
        text_right = rect.right() - (14 + (self.BARS * 9.0 + 12 if bars else 0.0))
        text_rect = QRectF(text_left, rect.top(), text_right - text_left, rect.height())
        fm = QFontMetrics(ui_font(16, bold=True))
        p.setFont(ui_font(16, bold=True))
        p.setPen(self.palette().windowText().color())
        p.drawText(QRectF(text_rect.left(), rect.top() + 9, text_rect.width(), 26), ALIGN_LEFT_VCENTER,
                   fm.elidedText(self._title, Qt.TextElideMode.ElideRight, int(text_rect.width())))
        p.setFont(ui_font(12))
        p.setPen(self.palette().link().color())
        p.drawText(QRectF(text_rect.left(), rect.top() + 34, text_rect.width(), 22), ALIGN_LEFT_VCENTER,
                   self._hint)
        p.end()


class BarWidget(QWidget):
    """Тонкая полоса прогресса; value=None — «Н/Д» (пустая тусклая полоса)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._value: float | None = None
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, fraction: float | None) -> None:
        self._value = None if fraction is None else max(0.0, min(1.0, fraction))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(*theme.CYAN, 45))
        p.drawRoundedRect(r, 3, 3)
        if self._value:
            p.setBrush(QColor(*theme.CYAN))
            p.drawRoundedRect(QRectF(0, 0, max(6.0, r.width() * self._value), r.height()), 3, 3)
        p.end()


class StatusLed(QWidget):
    """Индикатор состояния ассистента (без «зелёного = готов», пока голос не подключён)."""

    _COLORS = {
        AssistantState.IDLE: theme.mix(theme.CYAN, theme.NAVY, 0.45),
        AssistantState.LISTENING: theme.CYAN,
        AssistantState.THINKING: theme.CYAN_LIGHT,
        AssistantState.ACTING: theme.WHITE,
        AssistantState.SPEAKING: theme.BLUE_BRIGHT,
        AssistantState.ERROR: theme.ALERT,
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = AssistantState.IDLE
        self._pulse = 0.0
        self.setFixedSize(18, 18)

    def set_assistant_state(self, state: AssistantState) -> None:
        self._state = state
        self.update()

    def set_pulse(self, v: float) -> None:
        self._pulse = v
        if self._state != AssistantState.IDLE:
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self._COLORS[self._state]
        grow = 1.0 + (abs(self._pulse) * 3.0 if self._state != AssistantState.IDLE else 0.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(*c, 60))
        p.drawEllipse(QPointF(9, 9), 8.5 * min(grow, 1.2), 8.5 * min(grow, 1.2))
        p.setBrush(QColor(*c))
        p.drawEllipse(QPointF(9, 9), 5.0, 5.0)
        p.end()


class LevelMeter(QWidget):
    """Столбики уровня микрофона. Пока уровня нет (None) — ровные тусклые столбики:
    значения не выдумываются."""

    BARS = 28

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._history = [0.0] * self.BARS
        self._active = False
        self.setFixedSize(150, 40)

    def set_level(self, level: float | None) -> None:
        if level is None:
            if self._active:
                self._active = False
                self._history = [0.0] * self.BARS
                self.update()
            return
        self._active = True
        self._history = self._history[1:] + [max(0.0, min(1.0, level))]
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setPen(Qt.PenStyle.NoPen)
        step = self.width() / self.BARS
        for i, v in enumerate(self._history):
            h = 3.0 + (self.height() - 6.0) * v
            alpha = 235 if self._active else 70
            p.setBrush(QColor(*theme.mix(theme.BLUE_BRIGHT, theme.CYAN_LIGHT, v), alpha))
            p.drawRoundedRect(QRectF(i * step + 1, self.height() - h, step - 3, h), 1.5, 1.5)
        p.end()


class HotkeyEdit(QLineEdit):
    """Поле «нажмите сочетание»: читает модификаторы и код виртуальной клавиши (не зависит от раскладки)."""

    hotkey_captured = Signal(str)
    invalid = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMinimumWidth(190)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        from jarvisai.voice.hotkey import hotkey_from_capture
        if event.key() in (Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_Meta,
                           Qt.Key.Key_AltGr, Qt.Key.Key_Escape, Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            return                                      # одни модификаторы — ждём основную клавишу
        mods = event.modifiers()
        KM = Qt.KeyboardModifier
        text = hotkey_from_capture(bool(mods & KM.ControlModifier), bool(mods & KM.AltModifier),
                                   bool(mods & KM.ShiftModifier), bool(mods & KM.MetaModifier),
                                   int(event.nativeVirtualKey()))
        if text is None:
            self.invalid.emit()
            return
        self.setText(text)
        self.hotkey_captured.emit(text)
