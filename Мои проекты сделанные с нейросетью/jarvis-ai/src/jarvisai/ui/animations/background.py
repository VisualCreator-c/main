"""Фон: слоёный и кэшированный.

* Базовый слой (градиент, виньетка, сетка, кольца, платформа, туманности, свечение за курсором, гало
  сферы) собирается в одну картинку и пересобирается ТОЛЬКО когда изменился (курсор сдвинулся,
  сфера сменила яркость, туманность прошла заметный путь). В остальное время — один блит.
* Дождь и частицы — заранее нарисованные спрайты (блит вместо тысяч пунктирных штрихов).
* Динамика берётся из СНИМКА, сделанного на последнем «тике фона» (`advance`): перерисовка одной
  сферы не сдвигает дождь на её границе, и фон не вычисляется заново.
* paintEvent уважает область перерисовки: при кадре «только сфера» рисуется лишь её прямоугольник.
"""
from __future__ import annotations

import math
from time import perf_counter

import numpy as np

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen, QPixmap, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QWidget

from jarvisai.ui import theme
from jarvisai.ui.animations.engine import AnimationEngine, FrameState
from jarvisai.ui.animations.winter import paint_landscape

LEVELS = 10
DOT_RADII = (1.3, 1.9, 2.6, 3.4, 4.4)
RAIN_SPRITE_W = (5, 7, 9)
RAIN_SPRITE_H = 480
GRID_STEP = 88


def _transparent(w: int, h: int, dpr: float) -> QPixmap:
    pm = QPixmap(max(1, int(w * dpr)), max(1, int(h * dpr)))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    return pm


def _radial_sprite(diameter: int, stops: list[tuple[float, tuple[int, int, int, int]]]) -> QPixmap:
    d = max(2, diameter)
    pm = _transparent(d, d, 1.0)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QRadialGradient(QPointF(d / 2.0, d / 2.0), d / 2.0)
    for pos, (r, gg, b, a) in stops:
        g.setColorAt(pos, QColor(r, gg, b, a))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(g))
    p.drawEllipse(QPointF(d / 2.0, d / 2.0), d / 2.0, d / 2.0)
    p.end()
    return pm


class BackgroundWidget(QWidget):
    def __init__(self, engine: AnimationEngine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._engine = engine
        self.last_paint_ms = 0.0        # стоимость последнего advance() (подготовка кадра)
        self.paint_ms = 0.0             # сглаженная стоимость paintEvent
        self.base_rebuilds = 0          # счётчик пересборок базового слоя (для замеров)
        self._key: tuple | None = None            # (w, h, dpr): при смене сбрасываем кэши
        self._static: QPixmap | None = None
        self._base: QPixmap | None = None
        self._base_sig: tuple | None = None
        self._glow: QPixmap | None = None
        self._blobs: list[QPixmap] = []
        self._halos: dict[tuple[int, bool], QPixmap] = {}
        self._dots: list[QPixmap] = []
        self._rain_sprites: list[QPixmap] = []
        # снимок динамики на момент последнего advance()
        self._rain = None
        self._parts = None
        self._focus = (0.5, 0.45)
        self._home_decoration = True
        self._light = False
        self._winter = False
        self._custom_background: tuple[tuple[str, ...], str] | None = None
        # центр сферы (доли окна), её радиус в px, центр кнопки микрофона (доли окна)
        self._anchor = (0.5, 0.47, 200.0, 0.5, 0.88)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    @property
    def cost_ms(self) -> float:
        """Полная стоимость одного тика фона для регулятора качества."""
        return self.last_paint_ms + self.paint_ms

    # ---------- привязка декора к реальной раскладке ----------
    def set_anchor(self, ax: float, ay: float, radius: float, px: float, py: float) -> None:
        new = (float(ax), float(ay), float(radius), float(px), float(py))
        old = self._anchor
        if (abs(new[0] - old[0]) < 0.002 and abs(new[1] - old[1]) < 0.002 and abs(new[2] - old[2]) < 1.5
                and abs(new[3] - old[3]) < 0.002 and abs(new[4] - old[4]) < 0.002):
            return
        self._anchor = new
        self._static = None
        self._halos.clear()
        self._base_sig = None

    def set_home_decoration(self, enabled: bool) -> None:
        """Keep the sphere's rings and microphone platform on their own page."""
        if self._home_decoration == enabled:
            return
        self._home_decoration = enabled
        self._static = None
        self._base_sig = None
        self.update()

    def set_theme(self, mode: str, winter: bool = False) -> None:
        light = mode == "light"
        if (light, winter) == (self._light, self._winter):
            return
        self._light = light
        self._winter = winter
        self._static = self._base = None
        self._base_sig = None
        self._dots.clear()
        self._rain_sprites.clear()
        self.update()

    def set_custom_background(self, colors: tuple[str, ...] = (), direction: str = "vertical") -> None:
        background = (colors, direction) if colors else None
        if self._custom_background != background:
            self._custom_background = background
            self._static = self._base = None
            self._base_sig = None
            self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802 (имя задано Qt)
        self._key = None
        super().resizeEvent(event)

    def _ensure(self, w: int, h: int, dpr: float) -> None:
        if self._key != (w, h, dpr):
            self._key = (w, h, dpr)
            self._static = self._base = self._glow = None
            self._base_sig = None
            self._blobs = []
            self._halos.clear()

    # ---------- кэшируемые слои ----------
    def _build_static(self, w: int, h: int, dpr: float) -> QPixmap:
        pm = _transparent(w, h, dpr)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ax, ay, r0, mx, my = self._anchor
        cx, cy, bx, by = ax * w, ay * h, mx * w, my * h

        if self._winter:
            paint_landscape(p, w, h, self._light)
        elif self._custom_background is None:
            lin = QLinearGradient(0, 0, 0, h)
            lin.setColorAt(0.0, QColor("#adb8c4" if self._light else "#0c0f15"))
            lin.setColorAt(0.55, QColor("#a5b1bf" if self._light else "#10151e"))
            lin.setColorAt(1.0, QColor("#9ba9b9" if self._light else "#141b26"))
            p.fillRect(0, 0, w, h, QBrush(lin))
        else:
            colors, direction = self._custom_background
            brush = theme.background_brush(colors, direction, w, h, "light" if self._light else "dark")
            p.fillRect(0, 0, w, h, brush)
        haze = QRadialGradient(QPointF(cx, cy), max(w, h) * 0.45)
        haze.setColorAt(0.0, QColor(20, 90, 220, 18 if self._light else 26))
        haze.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.fillRect(0, 0, w, h, QBrush(haze))

        # сетка из крестиков: заполняет пустые края, у центра почти не видна
        diag = math.hypot(w, h) / 2.0
        for gy in range(GRID_STEP // 2, h, GRID_STEP):
            for gx in range(GRID_STEP // 2, w, GRID_STEP):
                d = min(1.0, math.hypot(gx - cx, gy - cy) / diag)
                a = int((14 + 46 * d) * (0.33 if self._winter else 1))
                p.setPen(QPen(QColor(110, 190, 255, a), 1.0))
                p.drawLine(gx - 3, gy, gx + 3, gy)
                p.drawLine(gx, gy - 3, gx, gy + 3)

        if self._home_decoration:
            # концентрические HUD-кольца вокруг сферы с делениями и пунктирными дугами
            p.setBrush(Qt.BrushStyle.NoBrush)
            for k, a in ((1.95, 38), (2.45, 30), (3.1, 22), (3.9, 15), (4.9, 10)):
                p.setPen(QPen(QColor(90, 180, 255, a), 1.2))
                p.drawEllipse(QPointF(cx, cy), r0 * k, r0 * k)
            rin = r0 * 2.45
            for i in range(120):
                ang = i * math.tau / 120
                ln = 7 if i % 5 == 0 else 3.5
                p.setPen(QPen(QColor(120, 210, 255, 55 if i % 5 == 0 else 30), 1.0))
                p.drawLine(QPointF(cx + rin * math.cos(ang), cy + rin * math.sin(ang)),
                           QPointF(cx + (rin + ln) * math.cos(ang), cy + (rin + ln) * math.sin(ang)))
            arc = QPen(QColor(80, 190, 255, 90), 2.2)
            arc.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(arc)
            rr = r0 * 3.1
            for start, span in ((20, 36), (150, 20), (255, 44)):
                p.drawArc(QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr), start * 16, span * 16)

            if self._winter:
                # Warm pinpoints along the outer orbit, baked into the static layer.
                for degree in (16, 39, 64, 92, 126, 154, 191, 221, 249, 275, 309, 340):
                    angle = math.radians(degree)
                    center = QPointF(cx + rin * math.cos(angle), cy + rin * math.sin(angle))
                    color = (132, 88, 43) if self._light else (255, 202, 127)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(*color, 32))
                    p.drawEllipse(center, 4.0, 4.0)
                    p.setBrush(QColor(*color, 165))
                    p.drawEllipse(center, 1.45, 1.45)

            # «платформа» под кнопкой микрофона (как на макете)
            p.save()
            p.translate(bx, by)
            p.scale(1.0, 0.16)
            g = QRadialGradient(QPointF(0, 0), 560)
            g.setColorAt(0.0, QColor(40, 160, 255, 120))
            g.setColorAt(0.5, QColor(20, 100, 240, 50))
            g.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(QPointF(0, 0), 560, 560)
            p.restore()
            p.setBrush(Qt.BrushStyle.NoBrush)
            for rx, a in ((240, 80), (340, 55), (470, 36), (640, 22)):
                p.setPen(QPen(QColor(90, 190, 255, a), 1.4))
                p.drawEllipse(QPointF(bx, by), rx, rx * 0.13)

        # виньетка: затемнение к краям, чтобы взгляд шёл к центру
        vig = QRadialGradient(QPointF(w / 2.0, h / 2.0), math.hypot(w, h) * 0.62)
        vig.setColorAt(0.0, QColor(0, 0, 0, 0))
        vig.setColorAt(0.62, QColor(0, 0, 0, 0))
        vig.setColorAt(1.0, QColor(41, 77, 131, 24) if self._light else QColor(*theme.NAVY_DEEP, 115))
        p.fillRect(0, 0, w, h, QBrush(vig))
        p.end()
        return pm

    def _glow_sprite(self, w: int, h: int) -> QPixmap:
        if self._glow is None:
            d = int(min(2000, max(w, h) * 0.95))
            self._glow = _radial_sprite(d, [(0.0, (40, 140, 255, 130)), (0.35, (20, 90, 220, 66)),
                                            (0.7, (10, 50, 150, 22)), (1.0, (0, 0, 0, 0))])
        return self._glow

    def _blob_sprites(self, w: int, h: int) -> list[QPixmap]:
        if not self._blobs:
            d = int(max(w, h) * 0.40)
            self._blobs = [
                _radial_sprite(d, [(0.0, (30, 100, 255, 78)), (0.5, (20, 70, 200, 34)), (1.0, (0, 0, 0, 0))]),
                _radial_sprite(d, [(0.0, (0, 190, 255, 52)), (0.5, (0, 120, 220, 24)), (1.0, (0, 0, 0, 0))]),
            ]
        return self._blobs

    def _halo(self, error: bool) -> QPixmap:
        r0 = self._anchor[2]
        key = (int(r0), error)
        sprite = self._halos.get(key)
        if sprite is None:
            rgb = theme.mix(theme.BLUE_BRIGHT, theme.ALERT, 1.0 if error else 0.0)
            sprite = _radial_sprite(int(r0 * 3.8), [(0.0, (*rgb, 95)), (0.45, (*rgb, 62)),
                                                    (0.75, (20, 80, 220, 26)), (1.0, (0, 0, 0, 0))])
            self._halos[key] = sprite
        return sprite

    def _dot_sprite(self, idx: int) -> QPixmap:
        if not self._dots:
            if self._winter:
                self._dots = [self._snow_sprite(radius, i >= 2) for i, radius in enumerate(DOT_RADII)]
            else:
                center, rim = (((73, 128, 185), (101, 152, 208)) if self._light else
                               ((225, 247, 255), (150, 225, 255)))
                for r in DOT_RADII:
                    self._dots.append(_radial_sprite(int(r * 7) | 1, [
                        (0.0, (*center, 255)), (0.18, (*rim, 205)),
                        (0.45, (60, 160, 255, 70)), (1.0, (0, 0, 0, 0))]))
        return self._dots[idx]

    def _snow_sprite(self, radius: float, flake: bool) -> QPixmap:
        rgb = (52, 100, 143) if self._light else (222, 245, 255)
        if not flake:
            return _radial_sprite(int(radius * 5) | 1, [(0.0, (*rgb, 230)), (0.39, (*rgb, 130)),
                                                       (1.0, (0, 0, 0, 0))])
        arm = radius * 1.32
        size = math.ceil(arm * 2 + 4)
        sprite = _transparent(size, size, 1.0)
        p = QPainter(sprite)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(*rgb, 213), 0.88)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.translate(size / 2, size / 2)
        for _ in range(6):
            p.drawLine(QLineF(0, 0, 0, -arm))
            p.drawLine(QLineF(0, -arm * .58, -arm * .23, -arm * .81))
            p.drawLine(QLineF(0, -arm * .58, arm * .23, -arm * .81))
            p.rotate(60)
        p.end()
        return sprite

    def _rain_sprite(self, wi: int) -> QPixmap:
        """Вертикальный «поток»: пунктир с яркой головой внизу и затуханием к хвосту. Короткий поток
        рисуется нижней частью спрайта."""
        if not self._rain_sprites:
            for w_, pitch, rad in zip(RAIN_SPRITE_W, (4.5, 5.0, 5.6), (0.7, 1.0, 1.4)):
                h_ = RAIN_SPRITE_H
                pm = _transparent(w_, h_, 1.0)
                p = QPainter(pm)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                p.setPen(Qt.PenStyle.NoPen)
                cx = w_ / 2.0
                trail = (76, 126, 187) if self._light else (130, 220, 255)
                head = (83, 134, 194) if self._light else (230, 250, 255)
                for i in range(int(h_ / pitch)):
                    a = (1.0 - i * pitch / h_) ** 1.6
                    p.setBrush(QColor(*trail, int(255 * a * 0.85)))
                    p.drawEllipse(QPointF(cx, h_ - 4.0 - i * pitch), rad, rad)
                g = QRadialGradient(QPointF(cx, h_ - 4.0), 3.0 + w_ * 0.45)
                g.setColorAt(0.0, QColor(*head, 255))
                g.setColorAt(0.4, QColor(140, 225, 255, 160))
                g.setColorAt(1.0, QColor(0, 0, 0, 0))
                p.setBrush(QBrush(g))
                p.drawEllipse(QPointF(cx, h_ - 4.0), 3.0 + w_ * 0.45, 3.0 + w_ * 0.45)
                p.end()
                self._rain_sprites.append(pm)
        return self._rain_sprites[wi]

    # ---------- подготовка кадра (вызывается аниматором на тиках фона) ----------
    def advance(self) -> bool:
        """Снимает снимок динамики и, если нужно, пересобирает базовый слой. Дёшево, когда
        курсор неподвижен и состояние не менялось. Возвращает True, если картинка могла измениться
        (базовый слой пересобран или есть движущиеся дождь/частицы): иначе окно можно не
        перерисовывать вовсе — каждая лишняя перерисовка — это ещё и лишняя композиция в DWM."""
        t0 = perf_counter()
        w, h = self.width(), self.height()
        if w < 2 or h < 2:
            return False
        dpr = float(self.devicePixelRatioF())
        self._ensure(w, h, dpr)
        st: FrameState = self._engine.state
        cfg = self._engine.config
        self._rain = tuple(a.copy() for a in st.rain)
        self._parts = tuple(a.copy() for a in st.particles)
        self._focus = st.focus
        sp = st.sphere
        sig = (round(st.focus[0] * w / 4.0), round(st.focus[1] * h / 4.0),
               int(st.t * 6.0) if cfg.nebula else 0, int(sp.glow * 20.0), int(sp.error_mix * 10.0),
               cfg.nebula, round(cfg.glow * 20.0))
        rebuilt = sig != self._base_sig
        if rebuilt:
            self._base = self._build_base(w, h, dpr, st, cfg)
            self._base_sig = sig
            self.base_rebuilds += 1
        self.last_paint_ms = (perf_counter() - t0) * 1000.0
        return rebuilt or len(self._rain[0]) > 0 or len(self._parts[0]) > 0

    def _build_base(self, w: int, h: int, dpr: float, st: FrameState, cfg) -> QPixmap:
        if self._static is None:
            self._static = self._build_static(w, h, dpr)
        pm = _transparent(w, h, dpr)
        p = QPainter(pm)
        p.drawPixmap(0, 0, self._static)
        if cfg.nebula:
            p.setOpacity(0.36 if self._light else 0.58)
            for i, blob in enumerate(self._blob_sprites(w, h)):
                bx = w * (0.5 + 0.32 * math.cos(st.t * 0.03 + i * 2.1))
                by = h * (0.5 + 0.28 * math.sin(st.t * 0.025 + i * 1.7))
                p.drawPixmap(int(bx - blob.width() / 2), int(by - blob.height() / 2), blob)
        fx, fy = st.focus                                   # самая яркая область — за курсором
        glow = self._glow_sprite(w, h)
        p.setOpacity((0.33 if self._light else 0.65) * (0.4 + 0.6 * cfg.glow))
        p.drawPixmap(int(fx * w - glow.width() / 2), int(fy * h - glow.height() / 2), glow)
        ax, ay = self._anchor[0], self._anchor[1]           # гало сферы
        sp = st.sphere
        for err, op in ((False, 1.0 - sp.error_mix), (True, sp.error_mix)):
            if self._home_decoration and op > 0.02:
                halo = self._halo(err)
                p.setOpacity(min(1.0, sp.glow * (1.1 if self._light else 0.82)) * op)
                p.drawPixmap(int(ax * w - halo.width() / 2), int(ay * h - halo.height() / 2), halo)
        p.end()
        return pm

    # ---------- рисование динамики по снимку ----------
    def _paint_rain(self, p: QPainter, w: int, h: int, clip) -> None:
        if self._rain is None or len(self._rain[0]) == 0:
            return
        xs, heads, lengths, alphas, depths = self._rain
        px = xs * w
        head_y = heads * h
        tail_y = (heads - lengths) * h
        sw = RAIN_SPRITE_W[-1]
        vis = ((px + sw >= clip.left()) & (px - sw <= clip.right())
               & (head_y + 8 >= clip.top()) & (tail_y <= clip.bottom()))
        for i in np.nonzero(vis)[0].tolist():
            wi = 0 if depths[i] < 0.45 else 1 if depths[i] < 0.75 else 2
            sprite = self._rain_sprite(wi)
            length = min(RAIN_SPRITE_H, max(8, int(lengths[i] * h)))
            p.setOpacity(min(1.0, float(alphas[i]) * (0.74 if self._home_decoration else 0.52)))
            p.drawPixmap(int(px[i] - RAIN_SPRITE_W[wi] / 2), int(head_y[i]) - length, sprite,
                         0, RAIN_SPRITE_H - length, RAIN_SPRITE_W[wi], length)
        p.setOpacity(1.0)

    def _paint_particles(self, p: QPainter, w: int, h: int, clip) -> None:
        if self._parts is None or len(self._parts[0]) == 0:
            return
        xy, alpha, size, depth = self._parts
        fx, fy = self._focus
        sx, sy = (fx - 0.5) * -70.0, (fy - 0.5) * -45.0      # параллакс: ближние смещаются сильнее
        px = xy[:, 0] * w + sx * depth
        py = xy[:, 1] * h + sy * depth
        vis = ((px + 12 >= clip.left()) & (px - 12 <= clip.right())
               & (py + 12 >= clip.top()) & (py - 12 <= clip.bottom()))
        for i in np.nonzero(vis)[0].tolist():
            sprite = self._dot_sprite(min(len(DOT_RADII) - 1, int(size[i] / 0.9)))
            p.setOpacity(min(1.0, float(alpha[i]) * (0.88 if self._home_decoration else 0.64)))
            p.drawPixmap(int(px[i] - sprite.width() / 2), int(py[i] - sprite.height() / 2), sprite)
        p.setOpacity(1.0)

    def paintEvent(self, event) -> None:  # noqa: N802
        t0 = perf_counter()
        key = (self.width(), self.height(), float(self.devicePixelRatioF()))
        if self._base is None or self._key != key:
            self.advance()
        if self._base is None:
            return
        w, h = self.width(), self.height()
        p = QPainter(self)
        p.setClipRegion(event.region())          # только грязная область, а не весь прямоугольник
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = event.rect()
        p.drawPixmap(0, 0, self._base)
        if not self._winter:
            self._paint_rain(p, w, h, clip)
        self._paint_particles(p, w, h, clip)
        if not self._home_decoration:
            p.setOpacity(1.0)
            p.fillRect(clip, QColor(213, 225, 237, 108) if self._light else QColor(14, 17, 23, 118))
        p.end()
        self.paint_ms = 0.8 * self.paint_ms + 0.2 * (perf_counter() - t0) * 1000.0
