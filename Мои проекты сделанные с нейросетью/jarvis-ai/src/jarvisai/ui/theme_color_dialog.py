"""Localized color controls for custom themes."""
from __future__ import annotations

import re

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QLinearGradient, QPainter, QPen, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSlider, QVBoxLayout, QWidget

from jarvisai.ui.widgets import ui_font


class ExpandableDialog(QDialog):
    def __init__(self, parent, tr) -> None:
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self._was_maximized = False
        self.fullscreen_button = QPushButton(self)
        self.fullscreen_button.setAutoDefault(False)
        self.fullscreen_button.clicked.connect(self._toggle_fullscreen)
        self._enter_text = tr.t("settings.custom_theme.fullscreen")
        self._exit_text = tr.t("settings.custom_theme.exit_fullscreen")
        self.fullscreen_button.setText(self._enter_text)
        self._fullscreen_shortcut = QShortcut(QKeySequence("F11"), self)
        self._fullscreen_shortcut.activated.connect(self._toggle_fullscreen)

    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            if self._was_maximized:
                self.showMaximized()
            else:
                self.showNormal()
            self.fullscreen_button.setText(self._enter_text)
            return
        self._was_maximized = self.isMaximized()
        self.showFullScreen()
        self.fullscreen_button.setText(self._exit_text)

    def reject(self) -> None:
        if self.isFullScreen():
            self._toggle_fullscreen()
        else:
            super().reject()


class _ColorPlane(QWidget):
    picked = Signal(float, float)

    def __init__(self, parent) -> None:
        super().__init__(parent)
        self.setMinimumHeight(170)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.hue = 0
        self.saturation = 0.0
        self.value = 1.0

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        width = self.width()
        height = self.height()
        saturation = QLinearGradient(0, 0, width, 0)
        saturation.setColorAt(0, QColor("white"))
        saturation.setColorAt(1, QColor.fromHsv(self.hue, 255, 255))
        intensity = QLinearGradient(0, 0, 0, height)
        intensity.setColorAt(0, QColor(0, 0, 0, 0))
        intensity.setColorAt(1, QColor("black"))
        painter.fillRect(self.rect(), saturation)
        painter.fillRect(self.rect(), intensity)
        point = QPointF(self.saturation * (width - 1), (1 - self.value) * (height - 1))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("black"), 3))
        painter.drawEllipse(point, 6, 6)
        painter.setPen(QPen(QColor("white"), 1.25))
        painter.drawEllipse(point, 6, 6)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._pick(event.position())

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._pick(event.position())

    def _pick(self, point: QPointF) -> None:
        saturation = min(1.0, max(0.0, point.x() / max(1, self.width() - 1)))
        value = 1 - min(1.0, max(0.0, point.y() / max(1, self.height() - 1)))
        self.picked.emit(saturation, value)


class ThemeColorDialog(ExpandableDialog):
    def __init__(self, initial: str, tr, parent) -> None:
        super().__init__(parent, tr)
        self.setWindowTitle(tr.t("settings.custom_theme.choose_color"))
        self.resize(580, 390)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        header = QHBoxLayout()
        title = QLabel(self.windowTitle())
        title.setFont(ui_font(18, bold=True))
        header.addWidget(title, 1)
        header.addWidget(self.fullscreen_button)
        layout.addLayout(header)
        self._plane = _ColorPlane(self)
        self._plane.setAccessibleName(tr.t("settings.custom_theme.color_plane"))
        layout.addWidget(self._plane, 1)
        self._hue = QSlider(Qt.Orientation.Horizontal, self)
        self._hue.setRange(0, 359)
        self._hue.setStyleSheet(
            "QSlider::groove:horizontal { height: 6px; border-radius: 3px;"
            "background: qlineargradient(x1:0,y1:0,x2:1,y2:0, stop:0 #FF0000, stop:.167 #FFFF00,"
            "stop:.333 #00FF00, stop:.5 #00FFFF, stop:.667 #0000FF, stop:.833 #FF00FF, stop:1 #FF0000); }"
            "QSlider::sub-page:horizontal, QSlider::add-page:horizontal { background: transparent; }"
        )
        hue = QLabel(tr.t("settings.custom_theme.color_hue"))
        hue.setBuddy(self._hue)
        self._hue.setAccessibleName(hue.text())
        hue_row = QHBoxLayout()
        hue_row.addWidget(hue)
        hue_row.addWidget(self._hue, 1)
        layout.addLayout(hue_row)
        footer = QHBoxLayout()
        self._swatch = QLabel(self)
        self._swatch.setFixedSize(34, 28)
        footer.addWidget(self._swatch)
        self._hex = QLineEdit(self)
        self._hex.setMaxLength(7)
        self._hex.setMinimumWidth(100)
        self._hex.setAccessibleName(tr.t("settings.custom_theme.color_code"))
        footer.addWidget(self._hex)
        footer.addStretch()
        cancel = QPushButton(tr.t("settings.custom_theme.cancel"))
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self._choose = QPushButton(tr.t("settings.custom_theme.color_apply"))
        self._choose.setObjectName("primary")
        self._choose.setDefault(True)
        self._choose.clicked.connect(self.accept)
        footer.addWidget(self._choose)
        layout.addLayout(footer)
        self._plane.picked.connect(self._change_plane)
        self._hue.valueChanged.connect(self._change_hue)
        self._hex.textEdited.connect(self._change_hex)
        self._set_color(QColor(initial), update_text=True)

    @property
    def color(self) -> str:
        return self._color.name().upper()

    def _set_color(self, color: QColor, *, update_text: bool) -> None:
        self._color = color
        hue, self._plane.saturation, self._plane.value, _ = color.getHsvF()
        if hue >= 0:
            self._plane.hue = min(359, round(hue * 360))
        self._hue.blockSignals(True)
        self._hue.setValue(self._plane.hue)
        self._hue.blockSignals(False)
        self._plane.update()
        self._swatch.setStyleSheet(f"border: 1px solid palette(mid); border-radius: 6px; background: {self.color};")
        if update_text:
            self._hex.setText(self.color)
        self._choose.setEnabled(True)

    def _change_hex(self, text: str) -> None:
        valid = re.fullmatch(r"#?[0-9a-fA-F]{6}", text) is not None
        self._choose.setEnabled(valid)
        if valid:
            self._set_color(QColor("#" + text.lstrip("#")), update_text=False)

    def _change_plane(self, saturation: float, value: float) -> None:
        self._set_color(QColor.fromHsvF(self._plane.hue / 360, saturation, value), update_text=True)

    def _change_hue(self, hue: int) -> None:
        self._plane.hue = hue
        self._change_plane(self._plane.saturation, self._plane.value)

    def accept(self) -> None:
        if self._choose.isEnabled():
            super().accept()
