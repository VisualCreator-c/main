"""Панель ресурсов (справа сверху): CPU, GPU, RAM, FPS. Температуры нет. Н/Д, если нет данных."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFontMetrics, QPainter, QPalette, QPen
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from jarvisai.system.monitor import ResourceSnapshot, format_percent, format_ram
from jarvisai.ui import theme
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import BarWidget, ui_font


class ResourcePanel(QFrame):
    def __init__(self, tr: QtTranslator, opacity: float = 0.6, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._opacity = opacity
        self._snap: ResourceSnapshot | None = None
        self._levels: dict[str, int] = {}
        self._fps: float | None = None
        self._compact: bool | None = None
        self._tags = {k: QLabel() for k in ("cpu", "gpu", "ram", "fps")}
        self._values = {k: QLabel() for k in ("cpu", "gpu", "ram", "fps")}
        self._subs = {k: QLabel() for k in ("gpu", "ram")}
        self._bars = {k: BarWidget() for k in ("cpu", "gpu", "ram")}
        self._meters = {}
        grid = QGridLayout(self)
        self._grid = grid
        for key in self._tags:
            self._tags[key].setFont(ui_font(14, bold=True))
            self._values[key].setFont(ui_font(14))
            if key in self._bars:
                meter = QWidget()
                mid = QVBoxLayout(meter)
                mid.setContentsMargins(0, 0, 0, 0)
                mid.setSpacing(3)
                if key in self._subs:
                    self._subs[key].setFont(ui_font(11))
                    self._subs[key].setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
                    self._subs[key].setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
                    mid.addWidget(self._subs[key])
                mid.addWidget(self._bars[key])
                self._meters[key] = meter
        self._tint("gpu", None)
        self.set_compact(False)
        self.retranslate()

    def set_opacity(self, opacity: float) -> None:
        self._opacity = opacity
        self.update()

    def set_compact(self, compact: bool) -> None:
        """Use one short row of metrics when the sphere and panel share vertical space."""
        if compact == self._compact:
            return
        self._compact = compact
        grid = self._grid
        for widget in (*self._tags.values(), *self._values.values(), *self._meters.values()):
            grid.removeWidget(widget)
        grid.setContentsMargins(*(14, 8, 14, 8) if compact else (16, 11, 16, 11))
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(3 if compact else 7)
        for col in range(4):
            grid.setColumnStretch(col, int(compact or col == 1))
        for index, key in enumerate(self._tags):
            tag, value = self._tags[key], self._values[key]
            tag.setAlignment(Qt.AlignmentFlag.AlignCenter if compact else Qt.AlignmentFlag.AlignVCenter)
            value.setAlignment(Qt.AlignmentFlag.AlignCenter if compact else Qt.AlignmentFlag.AlignRight |
                               Qt.AlignmentFlag.AlignVCenter)
            tag.setFont(ui_font(11 if compact else 13, bold=True))
            value.setFont(ui_font(15 if compact else 13, bold=compact and key not in ("cpu", "gpu")))
            grid.addWidget(tag, 0 if compact else index, index if compact else 0)
            grid.addWidget(value, 1 if compact else index, index if compact else 2)
            if key in self._meters:
                meter = self._meters[key]
                if compact:
                    grid.addWidget(meter, 2, index, Qt.AlignmentFlag.AlignBottom)
                else:
                    grid.addWidget(meter, index, 1)
        for sub in self._subs.values():
            sub.setAlignment(Qt.AlignmentFlag.AlignCenter if compact else Qt.AlignmentFlag.AlignLeft)
        self.setFixedWidth(350 if compact else 330)
        self._refresh()
        self.updateGeometry()

    def update_snapshot(self, snap: ResourceSnapshot, fps: float | None) -> None:
        self._snap, self._fps = snap, fps
        self._refresh()

    def retranslate(self) -> None:
        for key, lab in self._tags.items():
            lab.setText(self._tr.t(f"res.{key}"))
        self._refresh()

    def _tint(self, key: str, pct: float | None) -> None:
        """Число краснеет при высокой загрузке: жёлтое от 75 %, красное от 90 %. Стиль меняется только на границах."""
        level = 0 if pct is None or pct < 75 else (1 if pct < 90 else 2)
        if self._levels.get(key) == level:
            return
        self._levels[key] = level
        color = (None, theme.GOLD, theme.ALERT)[level]
        style = "font-weight: normal;" if key == "gpu" else ""
        if color is not None:
            style += f"color: {theme.text_color(color)};"
        self._values[key].setStyleSheet(style)

    def _refresh(self) -> None:
        na = self._tr.t("res.na")
        s = self._snap
        if s is None:
            for v in self._values.values():
                v.setText(na)
            for b in self._bars.values():
                b.set_value(None)
            for sub in self._subs.values():
                sub.setText("")
            return
        for key, pct in (("cpu", s.cpu_percent), ("gpu", s.gpu_percent), ("ram", s.ram_percent)):
            self._tint(key, pct)
        self._values["cpu"].setText(format_percent(s.cpu_percent, na))
        self._bars["cpu"].set_value(None if s.cpu_percent is None else s.cpu_percent / 100.0)
        self._values["gpu"].setText(format_percent(s.gpu_percent, na))
        self._bars["gpu"].set_value(None if s.gpu_percent is None else s.gpu_percent / 100.0)
        name = s.gpu_name or na
        self._values["ram"].setText(format_percent(s.ram_percent, na))
        self._bars["ram"].set_value(None if s.ram_percent is None else s.ram_percent / 100.0)
        ram = format_ram(s.ram_used_gb, s.ram_total_gb, na)
        for key, text in (("gpu", name), ("ram", ram)):
            label = self._subs[key]
            label.setText(QFontMetrics(label.font()).elidedText(text, Qt.TextElideMode.ElideRight,
                                                                 70 if self._compact else 170))
            label.setToolTip(text)
            self._values[key].setToolTip(text)
        self._values["fps"].setText(na if self._fps is None else f"{self._fps:.0f}")

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        fill = self.palette().color(QPalette.ColorRole.Base)
        fill.setAlphaF(theme.panel_alpha(.88, self._opacity))
        p.setBrush(fill)
        stroke = self.palette().color(QPalette.ColorRole.Mid)
        p.setPen(QPen(stroke, 1.0))
        p.drawRoundedRect(r, 14, 14)
        p.end()
