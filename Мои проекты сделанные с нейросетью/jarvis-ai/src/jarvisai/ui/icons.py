"""Иконки, нарисованные кодом (без внешних файлов, лицензий и растров)."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

NAMES = ("send", "panel_right", "home", "chat", "terminal", "gear", "crown", "chevron_left", "chevron_right", "mic", "stop",
         "volume", "volume_off", "list", "minimize", "maximize", "restore", "close", "attachment", "timer")


def _poly(*pts: tuple[float, float]) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in pts])


def _draw(p: QPainter, name: str, color: QColor) -> None:
    """Рисует в системе координат 24×24."""
    pen = QPen(color, 1.8)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if name == "send":
        p.drawPolyline(_poly((3, 10), (21, 3), (14, 21), (10, 14), (3, 10)))
        p.drawLine(QPointF(10, 14), QPointF(21, 3))
    elif name == "panel_right":
        p.drawRoundedRect(QRectF(3, 4, 18, 16), 3, 3)
        p.drawLine(QPointF(15, 4), QPointF(15, 20))
        p.drawPolyline(_poly((8, 9), (11, 12), (8, 15)))
    elif name == "home":
        p.drawPolyline(_poly((3, 12), (12, 3.5), (21, 12)))
        p.drawPolyline(_poly((5.5, 10), (5.5, 20.5), (18.5, 20.5), (18.5, 10)))
        p.drawPolyline(_poly((10, 20.5), (10, 14.5), (14, 14.5), (14, 20.5)))
    elif name == "chat":
        p.drawRoundedRect(QRectF(3, 4, 18, 13), 3.5, 3.5)
        p.drawPolyline(_poly((8, 17), (8, 21), (12, 17)))
        dot = QPen(color, 2.6)
        dot.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(dot)
        for x in (8, 12, 16):
            p.drawPoint(QPointF(x, 10.5))
    elif name == "terminal":
        p.drawRoundedRect(QRectF(3, 4, 18, 16), 2.8, 2.8)
        p.drawPolyline(_poly((7, 9), (10, 12), (7, 15)))
        p.drawLine(QPointF(12, 15), QPointF(17, 15))
    elif name == "gear":
        p.drawEllipse(QPointF(12, 12), 3.2, 3.2)
        p.drawEllipse(QPointF(12, 12), 7.0, 7.0)
        thick = QPen(color, 2.8)
        thick.setCapStyle(Qt.PenCapStyle.FlatCap)
        p.setPen(thick)
        for k in range(8):
            a = k * math.pi / 4
            p.drawLine(QPointF(12 + 7.4 * math.cos(a), 12 + 7.4 * math.sin(a)),
                       QPointF(12 + 10.2 * math.cos(a), 12 + 10.2 * math.sin(a)))
    elif name == "crown":
        p.setBrush(color)
        p.drawPolygon(_poly((3, 19), (3, 8), (8, 13), (12, 4.5), (16, 13), (21, 8), (21, 19)))
    elif name == "chevron_left":
        p.drawPolyline(_poly((15, 5), (8, 12), (15, 19)))
    elif name == "chevron_right":
        p.drawPolyline(_poly((9, 5), (16, 12), (9, 19)))
    elif name == "mic":
        p.drawRoundedRect(QRectF(9, 2.5, 6, 12), 3, 3)
        p.drawArc(QRectF(5.5, 7.5, 13, 11), 180 * 16, 180 * 16)
        p.drawLine(QPointF(12, 18.5), QPointF(12, 21.5))
        p.drawLine(QPointF(8.5, 21.5), QPointF(15.5, 21.5))
    elif name == "attachment":
        path = QPainterPath(QPointF(16, 8))
        path.lineTo(16, 16.5)
        path.cubicTo(16, 20.4, 8, 20.4, 8, 16.5)
        path.lineTo(8, 6.5)
        path.cubicTo(8, 2.5, 13, 2.5, 13, 6.5)
        path.lineTo(13, 15.5)
        path.cubicTo(13, 17.5, 10.5, 17.5, 10.5, 15.5)
        path.lineTo(10.5, 7.5)
        p.drawPath(path)
    elif name == "stop":
        p.setBrush(color)
        p.drawRoundedRect(QRectF(6.5, 6.5, 11, 11), 2.5, 2.5)
    elif name in ("volume", "volume_off"):
        p.drawPolygon(_poly((3.5, 9.5), (7.5, 9.5), (12.5, 5), (12.5, 19), (7.5, 14.5), (3.5, 14.5)))
        if name == "volume":
            p.drawArc(QRectF(10.5, 8, 7, 8), -50 * 16, 100 * 16)
            p.drawArc(QRectF(8.5, 4.5, 12, 15), -50 * 16, 100 * 16)
        else:
            p.drawLine(QPointF(16, 9.5), QPointF(21, 14.5))
            p.drawLine(QPointF(21, 9.5), QPointF(16, 14.5))
    elif name == "list":
        for y in (6, 12, 18):
            p.drawLine(QPointF(9, y), QPointF(20.5, y))
            p.drawPoint(QPointF(4.5, y))
    elif name == "timer":
        p.drawEllipse(QPointF(12, 13), 7.5, 7.5)
        p.drawLine(QPointF(9.5, 2.5), QPointF(14.5, 2.5))
        p.drawLine(QPointF(12, 2.5), QPointF(12, 5.5))
        p.drawLine(QPointF(12, 9), QPointF(12, 13))
        p.drawLine(QPointF(12, 13), QPointF(15, 14.5))
    elif name == "minimize":
        p.drawLine(QPointF(5.5, 12), QPointF(18.5, 12))
    elif name == "maximize":
        p.drawRect(QRectF(5.5, 5.5, 13, 13))
    elif name == "restore":
        p.drawRect(QRectF(5.5, 9.5, 9.5, 9.5))
        p.drawPolyline(_poly((9, 9.5), (9, 5.5), (18.5, 5.5), (18.5, 15), (15, 15)))
    elif name == "close":
        p.drawLine(QPointF(5.5, 5.5), QPointF(18.5, 18.5))
        p.drawLine(QPointF(18.5, 5.5), QPointF(5.5, 18.5))
    else:
        raise ValueError(f"unknown icon: {name}")


def icon_pixmap(name: str, size: int, color: QColor, dpr: float = 2.0) -> QPixmap:
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 24.0, size / 24.0)
    _draw(p, name, color)
    p.end()
    return pm


def make_icon(name: str, color: QColor, size: int = 24) -> QIcon:
    return QIcon(icon_pixmap(name, size, color))
