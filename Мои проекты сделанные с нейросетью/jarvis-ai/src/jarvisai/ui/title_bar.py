"""Заголовок окна: логотип, название, версия, значок тарифа, кнопки окна. Окно безрамочное:
перемещение и изменение размера делегируются системе (startSystemMove / startSystemResize)."""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from jarvisai import BUILD_DATE, __version__, build_flags
from jarvisai.settings.paths import resource_path
from jarvisai.ui import theme
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.timer_badge import TimerBadge
from jarvisai.ui.widgets import IconButton, ui_font


class LogoMark(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(40, 40)
        self._winter = False
        self._winter_icon: QIcon | None = None

    def set_winter_theme(self, enabled: bool) -> None:
        if enabled != self._winter:
            self._winter = enabled
            if enabled and self._winter_icon is None:
                self._winter_icon = QIcon(str(resource_path("jarvisai/assets/JarvisAI.ico")))
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._winter and self._winter_icon and not self._winter_icon.isNull():
            self._winter_icon.paint(p, self.rect())
            p.end()
            return
        c = QPointF(20, 20)
        p.setPen(QPen(QColor(*theme.CYAN, 200), 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, 17, 17)
        p.setPen(QPen(QColor(*theme.CYAN_LIGHT, 120), 1.2))
        p.drawEllipse(c, 13, 13)
        g = QRadialGradient(c, 10)
        g.setColorAt(0.0, QColor(*theme.WHITE))
        g.setColorAt(0.5, QColor(*theme.CYAN, 230))
        g.setColorAt(1.0, QColor(*theme.BLUE, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(c, 10, 10)
        p.end()


class TitleBar(QWidget):
    minimize_requested = Signal()
    maximize_toggle_requested = Signal()
    close_requested = Signal()

    def __init__(self, tr: QtTranslator, tier_key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._tier_key = tier_key
        self._maximized = False
        self.setFixedHeight(72)
        identity = QFrame(self)
        identity.setObjectName("jarvisIdentity")
        identity.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        identity.setStyleSheet(
            "QFrame#jarvisIdentity { background: palette(midlight); border: 1px solid palette(mid);"
            " border-radius: 15px; }")
        brand = QHBoxLayout(identity)
        brand.setContentsMargins(11, 5, 12, 5)
        brand.setSpacing(10)
        self._logo = LogoMark()
        brand.addWidget(self._logo)
        labels = QVBoxLayout()
        labels.setSpacing(0)
        name = QLabel("JarvisAI")
        name.setFont(ui_font(21, bold=True))
        ver = self._version = QLabel()
        ver.setFont(ui_font(11))
        ver.setStyleSheet(f"color: {theme.text_color(theme.MUTED)};")
        labels.addWidget(name)
        labels.addWidget(ver)
        brand.addLayout(labels)
        brand.addSpacing(8)
        self._badge = QLabel()
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._badge.setFixedHeight(28)
        self._badge.setFont(ui_font(13, bold=True))
        self._badge.setStyleSheet(
            f"color: {theme.text_color(theme.CYAN_LIGHT)}; padding: 2px 12px;"
            " border: 1px solid palette(mid); background: palette(alternate-base); border-radius: 8px;")
        brand.addWidget(self._badge)
        self._min = IconButton("minimize", theme.ICON_BLUE, size=20)
        self._max = IconButton("maximize", theme.ICON_BLUE, size=20)
        self._close = IconButton("close", theme.ICON_BLUE, size=20, hover_alpha=0.0)
        self._close.setStyleSheet(
            "QToolButton { background: transparent; border: none; border-radius: 8px; padding: 6px; }"
            f"QToolButton:hover {{ background: {theme.css_rgba(theme.ALERT, 0.55)}; }}")
        self._min.clicked.connect(self.minimize_requested)
        self._max.clicked.connect(self.maximize_toggle_requested)
        self._close.clicked.connect(self.close_requested)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 9, 14, 9)
        lay.setSpacing(12)
        lay.addWidget(identity)
        lay.addStretch(1)
        self.timers = TimerBadge(tr)
        lay.addWidget(self.timers)
        for b in (self._min, self._max, self._close):
            lay.addWidget(b)
        self.retranslate()

    def set_tier_key(self, key: str) -> None:
        self._tier_key = key
        self.retranslate()

    def set_winter_theme(self, enabled: bool) -> None:
        self._logo.set_winter_theme(enabled)

    def set_maximized(self, maximized: bool) -> None:
        self._maximized = maximized
        self._max.set_icon("restore" if maximized else "maximize")
        self._max.setToolTip(self._tr.t("win.restore" if maximized else "win.maximize"))

    def retranslate(self) -> None:
        version = f"v{__version__}"
        if build_flags.BUILD_CHANNEL == "development":
            version = f"{self._tr.t('sub.test_build')} · {version}"
        self._version.setText(version)
        self._version.setToolTip(f"{build_flags.BUILD_CHANNEL} · {BUILD_DATE}")
        self._badge.setText(self._tr.t(self._tier_key))
        self._min.setToolTip(self._tr.t("win.minimize"))
        self._max.setToolTip(self._tr.t("win.restore" if self._maximized else "win.maximize"))
        self._close.setToolTip(self._tr.t("win.close"))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None:
                handle.startSystemMove()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.maximize_toggle_requested.emit()
        super().mouseDoubleClickEvent(event)
