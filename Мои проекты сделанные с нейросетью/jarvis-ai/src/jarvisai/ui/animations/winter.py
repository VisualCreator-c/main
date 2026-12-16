"""Static holiday decorations painted into the existing background and sphere caches."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient


def paint_landscape(painter: QPainter, width: int, height: int, light: bool) -> None:
    sky = QLinearGradient(0, 0, width * .7, height)
    colors = ("#e9f1f5", "#d4e9e9", "#a9c8cd") if light else ("#0e1d2c", "#19403e", "#172a36")
    for position, color in zip((0.0, .58, 1.0), colors, strict=True):
        sky.setColorAt(position, QColor(color))
    painter.fillRect(0, 0, width, height, QBrush(sky))

    painter.save()
    painter.scale(width, height)
    painter.setPen(Qt.PenStyle.NoPen)
    for level, color in ((.81, "#c5dcdf" if light else "#22454b"),
                         (.92, "#dae9eb" if light else "#213942")):
        drift = QPainterPath(QPointF(0, level))
        drift.cubicTo(.19, level - .13, .34, level + .09, .54, level + .03)
        drift.cubicTo(.68, level - .02, .85, level - .12, 1, level - .04)
        drift.lineTo(1, 1)
        drift.lineTo(0, 1)
        drift.closeSubpath()
        painter.fillPath(drift, QColor(color))
    painter.restore()

    # Keep the tallest silhouettes by the edges so they do not sit behind the main controls.
    trees = ((.015, .95, .22), (.065, .93, .12), (.109, .94, .18),
             (.161, .97, .085), (.255, .99, .075), (.319, .98, .055),
             (.782, .97, .07), (.839, .94, .13), (.89, .97, .21),
             (.943, .94, .12), (.986, .98, .24))
    painter.setPen(Qt.PenStyle.NoPen)
    for x, y, scale in trees:
        _paint_pine(painter, width * x, height * y, height * scale, light)
    _paint_lights(painter, width, height, light)


def _paint_pine(painter: QPainter, x: float, bottom: float, height: float, light: bool) -> None:
    painter.save()
    painter.translate(x, bottom)
    painter.scale(height, height)
    tree = QPolygonF([QPointF(x, y) for x, y in (
        (0, -1), (.16, -.66), (.085, -.69), (.26, -.40), (.135, -.45),
        (.35, -.15), (.065, -.19), (.065, 0), (-.06, 0), (-.06, -.18),
        (-.33, -.13), (-.14, -.45), (-.25, -.40), (-.08, -.69), (-.155, -.65),
    )])
    painter.setBrush(QColor("#749da1" if light else "#102a31"))
    painter.drawPolygon(tree)
    painter.setPen(QPen(QColor("#dbe9e9" if light else "#568082"), .021))
    for left, right, y in ((-.15, .13, -.68), (-.24, .22, -.43), (-.31, .28, -.17)):
        painter.drawLine(QPointF(left, y), QPointF(right, y))
    painter.restore()


def _paint_lights(painter: QPainter, width: int, height: int, light: bool) -> None:
    sag = min(82, height * .105)
    for start, end in ((.18, .55), (.55, .985)):
        cord = QPainterPath(QPointF(width * start, 8))
        cord.quadTo(width * (start + end) * .5, sag * 2 + 8, width * end, 8)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(62, 80, 83, 105) if light else QColor(126, 160, 139, 105), 1))
        painter.drawPath(cord)
        painter.setPen(Qt.PenStyle.NoPen)
        for index in range(1, 12):
            t = index / 12
            point = QPointF(width * (start + (end - start) * t), 12 + 4 * sag * t * (1 - t))
            rgb = ((196, 116, 38) if index % 3 else (169, 70, 79)) if light else (
                (255, 199, 108) if index % 3 else (238, 117, 125))
            glow = QRadialGradient(point, 9)
            glow.setColorAt(0, QColor(*rgb, 82))
            glow.setColorAt(1, QColor(*rgb, 0))
            painter.setBrush(QBrush(glow))
            painter.drawEllipse(point, 9, 9)
            painter.setBrush(QColor(*rgb, 220))
            painter.drawEllipse(point, 2, 3.1)


def sphere_hat() -> QPixmap:
    """Draw the hat once at a resolution suitable for scaling with the sphere."""
    image = QPixmap(600, 348)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(3, 3)
    cloth = QPainterPath(QPointF(23, 91))
    cloth.cubicTo(34, 62, 54, 28, 86, 16)
    cloth.cubicTo(109, 6, 135, 12, 150, 27)
    cloth.cubicTo(162, 38, 176, 46, 188, 55)
    cloth.cubicTo(171, 66, 146, 59, 133, 48)
    cloth.cubicTo(148, 61, 150, 73, 155, 81)
    cloth.cubicTo(133, 95, 50, 104, 23, 91)
    cloth.closeSubpath()
    red = QLinearGradient(36, 18, 151, 94)
    red.setColorAt(0, QColor("#fa8183"))
    red.setColorAt(.42, QColor("#d74754"))
    red.setColorAt(1, QColor("#7c2339"))
    painter.setPen(QPen(QColor("#861f3a"), 1.4))
    painter.setBrush(QBrush(red))
    painter.drawPath(cloth)

    cuff = QPainterPath(QPointF(23, 85))
    cuff.cubicTo(49, 87, 114, 76, 150, 74)
    cuff.cubicTo(169, 73, 173, 92, 157, 98)
    cuff.cubicTo(124, 109, 63, 114, 27, 111)
    cuff.cubicTo(9, 109, 7, 88, 23, 85)
    cuff.closeSubpath()
    fur = QLinearGradient(81, 75, 86, 114)
    fur.setColorAt(0, QColor("#ffffff"))
    fur.setColorAt(.5, QColor("#edf6f6"))
    fur.setColorAt(1, QColor("#a6c7d7"))
    painter.setPen(QPen(QColor("#8aaabf"), 1))
    painter.setBrush(QBrush(fur))
    painter.drawPath(cuff)
    tuft = QRadialGradient(QPointF(179, 50), 24)
    tuft.setColorAt(0, QColor("#ffffff"))
    tuft.setColorAt(1, QColor("#b3d0dc"))
    painter.setBrush(QBrush(tuft))
    painter.drawEllipse(QRectF(169, 45, 28, 28))
    painter.end()
    return image
