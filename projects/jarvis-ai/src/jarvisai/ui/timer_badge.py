"""A live countdown and a read-only list of running timers in the title bar."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QMenu, QToolButton

from jarvisai.tools.timers import Timer
from jarvisai.ui.icons import make_icon
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import ui_font


def _clock(seconds: int) -> str:
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


class TimerBadge(QToolButton):
    def __init__(self, tr: QtTranslator) -> None:
        super().__init__()
        self._tr = tr
        self._timers: tuple[tuple[Timer, int], ...] = ()
        self._timer_ids: tuple[int, ...] = ()
        self.setObjectName("timerCountdown")
        self.setFont(ui_font(15, bold=True))
        self.setIconSize(QSize(18, 18))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setStyleSheet("""
            QToolButton { color: palette(link); background: palette(midlight); padding: 6px 12px;
                          border: 1px solid palette(mid); border-radius: 11px; }
            QToolButton:hover { background: palette(alternate-base); }
            QToolButton:focus { border-color: palette(link); }
            QToolButton::menu-indicator { image: none; width: 0; }
        """)
        self._list = QMenu(self)
        self._list.setStyleSheet("QMenu::item:disabled { color: palette(window-text); }")
        self.setMenu(self._list)
        self._refresh_icon()
        tr.changed.connect(self._refresh)
        self.hide()

    def set_timers(self, timers: tuple[tuple[Timer, int], ...]) -> None:
        if timers != self._timers:
            self._timers = timers
            self._refresh()

    def _refresh(self) -> None:
        if not self._timers:
            self._list.hide()
            self._list.clear()
            self._timer_ids = ()
            self.hide()
            return
        first, seconds = self._timers[0]
        clock = _clock(seconds)
        label = self.fontMetrics().elidedText(first.name or f"№{first.number}", Qt.TextElideMode.ElideRight, 94)
        others = len(self._timers) - 1
        title = f"{clock}  ·  {label}" + (f"   +{others}" if others else "")
        self.setText(title.replace("&", "&&"))
        tooltip = self._tr.t("timer.active").format(count=len(self._timers))
        self.setAccessibleName(f"{self._tr.t('timer.countdown').format(clock=clock)} · {first.name or f'№{first.number}'}")
        self.setToolTip(tooltip)

        ids = tuple(timer.number for timer, _ in self._timers)
        if ids != self._timer_ids:
            self._list.clear()
            for _ in ids:
                self._list.addAction("").setEnabled(False)
            self._timer_ids = ids
        for action, (timer, remaining) in zip(self._list.actions(), self._timers, strict=True):
            name = self.fontMetrics().elidedText(timer.name or f"№{timer.number}", Qt.TextElideMode.ElideRight, 260)
            action.setText(f"{_clock(remaining)}     {name.replace('&', '&&')}")
        self.show()

    def _refresh_icon(self) -> None:
        self.setIcon(make_icon("timer", self.palette().color(QPalette.ColorRole.Link), 18))

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._refresh_icon()
