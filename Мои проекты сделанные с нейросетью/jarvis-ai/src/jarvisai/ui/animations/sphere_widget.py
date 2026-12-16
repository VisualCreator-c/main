"""Голографическая сфера. Рисуется кодом в стиле макета.

Состав: тело (кэшированный спрайт), «паутина» из узлов и связей с бегущими сигналами, облако
точек, меридианы и широты, два наклонных орбитальных кольца со спутниками, ободок, HUD-дуги
и деления, ядро. Эффекты состояний: волны (слушаю), сканер (выполняю), вращающееся кольцо
(обрабатываю), аудио-кольцо (слушаю/говорю). Цвет — голубой/синий; оттенок тревоги только
в состоянии «Ошибка».

Производительность: «структурный» слой (тело, паутина, облако точек, окружности — самое дорогое)
кэшируется в картинку и пересчитывается только при заметном изменении: поворот ≈0,5°, радиус 1,2 %,
свечение 1/16, оттенок 1/8. Каждый кадр рисуются лишь лёгкие эффекты (кольца, дуги, ядро, волны).
Точки в кэше рисуются без сглаживания (самый быстрый путь растра Qt), линии — со сглаживанием.
Гало сферы рисует фон, а не этот виджет.
"""
from __future__ import annotations

import math
from time import perf_counter

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient
from PySide6.QtWidgets import QSizePolicy, QWidget

from jarvisai.ui import theme
from jarvisai.ui.animations.engine import AnimationEngine
from jarvisai.ui.animations.geometry import (circle_points, depth_to_alpha, fibonacci_sphere,
                                              latitude_circle, nearest_edges, project,
                                              rotation_matrix)
from jarvisai.ui.animations.winter import sphere_hat

TILT = 0.38                 # наклон оси сферы к зрителю, рад
_LEVELS = 8
_RING2_ANGLE = -28.0        # наклон второго орбитального кольца, градусов
_MERIDIAN_AXES = [np.array(a, dtype=float) for a in
                  ([0.0, 1.0, 0.0], [1.0, 0.0, 0.0], [0.5, 0.0, 0.866], [-0.5, 0.0, 0.866])]
YAW_STEP = 0.0087          # ≈0,5° — шаг пересчёта кэшированного слоя
RADIUS_STEP = 0.012        # 1,2 % радиуса
PULSE_DAMPING = 0.4        # доля пульса, которую получает кэшированный слой
_AUDIO_BARS = 72
_THETA = np.linspace(0.0, 2.0 * math.pi, _AUDIO_BARS, endpoint=False)
_COS, _SIN = np.cos(_THETA), np.sin(_THETA)


def _transparent(w: int, h: int) -> QPixmap:
    pm = QPixmap(max(2, w), max(2, h))
    pm.fill(Qt.GlobalColor.transparent)
    return pm


class SphereWidget(QWidget):
    def __init__(self, engine: AnimationEngine, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._engine = engine
        self.last_paint_ms = 0.0
        self._pens: dict[tuple, QPen] = {}
        self._cfg_key: tuple[int, int] | None = None
        self._cloud = np.zeros((0, 3))
        self._nodes = np.zeros((0, 3))
        self._edges = np.zeros((0, 2), dtype=int)
        self._signal_edges = np.zeros(0, dtype=int)
        self._circles = np.vstack(
            [circle_points(a, 90) for a in _MERIDIAN_AXES]
            + [latitude_circle(math.radians(lat), 72) for lat in (-60, -30, 30, 60)])
        self.layer_renders = 0      # счётчик пересборок кэшированного слоя (для замеров)
        self._layer: tuple[tuple, QPixmap] | None = None
        self._color = ""
        self._scale = 1.0
        self._hue = 0.0
        self._saturation = 1.0
        self._brightness = 1.0
        self._body: tuple[int, QPixmap] | None = None
        self._core: tuple[int, QPixmap] | None = None
        self._winter_hat: QPixmap | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(260, 260)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    # ---------- геометрия виджета ----------
    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(560, 520)

    def set_appearance(self, color: str, scale: int) -> None:
        if self._color == color and self._scale == scale / 100:
            return
        self._color = color
        self._scale = scale / 100
        selected = QColor(color)
        if selected.isValid():
            self._hue = max(0.0, selected.hsvHueF())
            self._saturation = selected.hsvSaturationF()
            self._brightness = .58 + .42 * selected.valueF()
        self._body = self._core = self._layer = None
        self._pens.clear()
        self.update()

    def _tint(self, rgb: tuple[int, int, int]) -> tuple[int, int, int]:
        if not self._color:
            return rgb
        _, saturation, brightness, _ = QColor(*rgb).getHsvF()
        tint = QColor.fromHsvF(self._hue, saturation * self._saturation, brightness * self._brightness)
        return tint.red(), tint.green(), tint.blue()

    def nominal_radius(self) -> float:
        return min(self.width() / 3.1, self.height() / 2.9) * 0.82 * self._scale

    def dirty_rect(self) -> QRect:
        """Прямоугольник, внутри которого сфера рисует всё. Обновляем только его: остальное
        окно при кадре «только сфера» не перерисовывается."""
        r0 = self.nominal_radius()
        cx, cy = self.width() / 2.0, self.height() / 2.0
        hx, hy = r0 * 2.0, r0 * 1.9
        return QRect(int(cx - hx), int(cy - hy), int(2 * hx), int(2 * hy)).intersected(self.rect())

    # ---------- кэши ----------
    def _ensure_geometry(self, points: int, nodes: int) -> None:
        if self._cfg_key == (points, nodes):
            return
        self._cfg_key = (points, nodes)
        self._cloud = fibonacci_sphere(points)
        self._nodes = fibonacci_sphere(nodes)
        self._edges = nearest_edges(self._nodes, 3)
        n = len(self._edges)
        self._signal_edges = np.linspace(0, n - 1, 8).astype(int) if n else np.zeros(0, dtype=int)

    def _sprite_body(self, r0: float) -> QPixmap:
        key = int(r0)
        if self._body is None or self._body[0] != key:
            d = max(2, key * 2)
            pm = _transparent(d, d)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            g = QRadialGradient(QPointF(d * 0.5, d * 0.5), d * 0.5, QPointF(d * 0.32, d * 0.28))
            g.setColorAt(0.0, QColor(*self._tint((55, 144, 228)), 173))
            g.setColorAt(0.43, QColor(*self._tint((14, 67, 136)), 204))
            g.setColorAt(0.81, QColor(*self._tint((7, 25, 65)), 225))
            g.setColorAt(1.0, QColor(*self._tint((33, 94, 160)), 180))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(QRectF(0, 0, d, d))
            p.end()
            self._body = (key, pm)
        return self._body[1]

    def _sprite_core(self, r0: float) -> QPixmap:
        key = int(r0)
        if self._core is None or self._core[0] != key:
            d = max(2, int(key * 1.8))
            pm = _transparent(d, d)
            p = QPainter(pm)
            g = QRadialGradient(QPointF(d / 2.0, d / 2.0), d / 2.0)
            g.setColorAt(0.0, QColor(*theme.WHITE, 255))
            g.setColorAt(0.14, QColor(*self._tint(theme.CYAN_LIGHT), 207))
            g.setColorAt(0.39, QColor(*self._tint((59, 151, 255)), 100))
            g.setColorAt(0.76, QColor(*self._tint((27, 81, 220)), 31))
            g.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(QRectF(0, 0, d, d))
            p.end()
            self._core = (key, pm)
        return self._core[1]

    def _pen(self, rgb: tuple[int, int, int], alpha: float, width: float) -> QPen:
        level = max(0, min(_LEVELS, int(alpha * _LEVELS + 0.5)))
        key = (rgb, level, int(width * 10))
        pen = self._pens.get(key)
        if pen is None:
            pen = QPen(QColor(rgb[0], rgb[1], rgb[2], int(255 * level / _LEVELS)), width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            self._pens[key] = pen
            if len(self._pens) > 400:           # цвета меняются плавно — не даём кэшу разрастись
                self._pens.clear()
        return pen

    # ---------- примитивы ----------
    @staticmethod
    def _pts(xy: np.ndarray, mask: np.ndarray) -> QPolygonF:
        return QPolygonF([QPointF(x, y) for x, y in xy[mask].tolist()])

    def _dots(self, p: QPainter, xy: np.ndarray, mask: np.ndarray, rgb, alpha: float, width: float) -> None:
        if alpha <= 0.02 or not mask.any():
            return
        p.setPen(self._pen(rgb, alpha, width))
        p.drawPoints(self._pts(xy, mask))

    def _web(self, p: QPainter, xy: np.ndarray, depth: np.ndarray, mid, glow: float, back: bool) -> None:
        a, b = self._edges[:, 0], self._edges[:, 1]
        de = (depth[a] + depth[b]) * 0.5
        segs = np.stack([xy[a, 0], xy[a, 1], xy[b, 0], xy[b, 1]], axis=1)
        bands = (((-1.01, 0.0), 0.10 + 0.10 * glow),) if back else \
                (((0.0, 0.45), 0.16 + 0.18 * glow), ((0.45, 1.01), 0.29 + 0.27 * glow))
        for (lo, hi), alpha in bands:
            m = (de >= lo) & (de < hi)
            if m.any():
                p.setPen(self._pen(mid, alpha, 1.0))
                p.drawLines([QLineF(*r) for r in segs[m].tolist()])

    # ---------- кэшированный слой ----------
    def _render_layer(self, R: float, yaw: float, glow: float, err: float, r0: float) -> QPixmap:
        """Тело + паутина + облако точек + окружности для заданных (квантованных) параметров."""
        cfg = self._engine.config
        size = int(R * 2.16) + 2
        pm = _transparent(size, size)
        c = size / 2.0
        bright = theme.mix(self._tint(theme.CYAN_LIGHT), theme.ALERT, err)
        mid = theme.mix(self._tint(theme.BLUE_BRIGHT), theme.ALERT, err)
        rot = rotation_matrix(yaw, TILT)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(Qt.BrushStyle.NoBrush)
        body = self._sprite_body(r0)
        p.drawPixmap(QRectF(c - R, c - R, 2 * R, 2 * R), body, QRectF(body.rect()))

        xy_c, d_c = project(self._cloud, rot, c, c, R)
        xy_n, d_n = project(self._nodes, rot, c, c, R)
        xy_l, d_l = project(self._circles, rot, c, c, R)
        a_c = depth_to_alpha(d_c) * (0.45 + 0.55 * glow)

        if len(self._edges):
            self._web(p, xy_n, d_n, mid, glow, back=True)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)     # точки: быстрый путь без сглаживания
        back_c = d_c < 0
        if back_c.any():
            self._dots(p, xy_c, back_c, mid, float(a_c[back_c].mean()), 1)
        self._dots(p, xy_l, d_l < 0, mid, 0.16 + 0.16 * glow, 1)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if len(self._edges):
            self._web(p, xy_n, d_n, mid, glow, back=False)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self._dots(p, xy_l, d_l >= 0, bright, 0.23 + 0.37 * glow, 1.4)
        for lo, hi, width, boost in ((0.0, 0.45, 1.2, 0.65), (0.45, 0.8, 1.6, 0.85), (0.8, 1.01, 2.1, 1.0)):
            m = (d_c >= lo) & (d_c < hi)
            if m.any():
                self._dots(p, xy_c, m, bright, min(1.0, float(a_c[m].mean()) * 1.2 * boost), width)
        self._dots(p, xy_n, d_n > 0.15, bright, 0.40 + 0.35 * glow, 2.8)     # яркие узлы паутины
        p.end()
        return pm

    # ---------- рисование ----------
    def paintEvent(self, event) -> None:  # noqa: N802
        t0 = perf_counter()
        eng = self._engine
        sp, cfg = eng.state.sphere, eng.config
        self._ensure_geometry(cfg.sphere_points, cfg.sphere_nodes)
        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        r0 = self.nominal_radius()
        R = r0 * (1.0 + sp.pulse)
        glow = sp.glow
        bright = theme.mix(self._tint(theme.CYAN_LIGHT), theme.ALERT, sp.error_mix)
        mid = theme.mix(self._tint(theme.BLUE_BRIGHT), theme.ALERT, sp.error_mix)
        audio = min(1.0, sp.fx_listen + sp.fx_speak)

        # кэшированный слой: пересобираем только при заметном изменении
        unit = max(1.0, r0 * RADIUS_STEP)
        q_r = max(1, round(r0 * (1.0 + PULSE_DAMPING * sp.pulse) / unit))
        q_yaw, q_glow, q_err = int(sp.yaw / YAW_STEP), int(glow * 16.0), int(sp.error_mix * 8.0)
        key = (q_r, q_yaw, q_glow, q_err, cfg.sphere_points, cfg.sphere_nodes, int(r0))
        if self._layer is None or self._layer[0] != key:
            self._layer = (key, self._render_layer(q_r * unit, q_yaw * YAW_STEP, q_glow / 16.0,
                                                   q_err / 8.0, r0))
            self.layer_renders += 1
        layer = self._layer[1]
        r_layer = q_r * unit

        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(Qt.BrushStyle.NoBrush)

        # --- орбитальные кольца, дальние половины ---
        # A gentle change of inclination gives the orbits depth on the existing frame clock.
        tilt = math.sin(sp.ring_phase)
        ring_angle = _RING2_ANGLE + 8.0 * tilt
        rx1, ry1 = R * 1.58, R * (0.22 + 0.055 * tilt)
        rect1 = QRectF(cx - rx1, cy - ry1, 2 * rx1, 2 * ry1)
        rx2, ry2 = R * 1.42, R * 0.16
        rect2 = QRectF(-rx2, -ry2, 2 * rx2, 2 * ry2)
        p.setPen(self._pen(mid, 0.28 + 0.30 * glow, 1.4))
        p.drawArc(rect1, 0, 180 * 16)
        p.save()
        p.translate(cx, cy)
        p.rotate(ring_angle)
        p.drawArc(rect2, 0, 180 * 16)
        p.restore()

        # --- тело, паутина, облако (кэш) ---
        p.drawPixmap(int(cx - layer.width() / 2), int(cy - layer.height() / 2), layer)

        # --- сигналы бегут по рёбрам (8 точек, считаются каждый кадр) ---
        if len(self._signal_edges) and cfg.sphere_nodes >= 120:
            rot = rotation_matrix(sp.yaw, TILT)
            ends = self._edges[self._signal_edges]
            xy_a, d_a = project(self._nodes[ends[:, 0]], rot, cx, cy, r_layer)
            xy_b, d_b = project(self._nodes[ends[:, 1]], rot, cx, cy, r_layer)
            sig = []
            for k in range(len(ends)):
                if d_a[k] > 0.0 and d_b[k] > 0.0:
                    t = (sp.wave_phase * 0.22 + k / 8.0) % 1.0
                    sig.append(QPointF(xy_a[k, 0] * (1 - t) + xy_b[k, 0] * t,
                                       xy_a[k, 1] * (1 - t) + xy_b[k, 1] * t))
            if sig:
                p.setPen(self._pen(theme.WHITE, 0.95, 5.0))
                p.drawPoints(QPolygonF(sig))

        # --- сканер (выполняю / обрабатываю) ---
        busy = max(sp.fx_act, sp.fx_think)
        if busy > 0.03:
            band = R * 0.24
            y = cy - R + 2.0 * R * sp.scan
            g = QLinearGradient(0, y - band, 0, y + band)
            g.setColorAt(0.0, QColor(0, 0, 0, 0))
            g.setColorAt(0.5, QColor(*bright, int(150 * busy)))
            g.setColorAt(1.0, QColor(0, 0, 0, 0))
            clip = QPainterPath()
            clip.addEllipse(QPointF(cx, cy), R, R)
            p.save()
            p.setClipPath(clip)
            p.fillRect(QRectF(cx - R, y - band, 2 * R, 2 * band), QBrush(g))
            p.restore()

        # --- ядро ---
        core = self._sprite_core(r0)
        cs = R * (0.74 + 0.22 * glow)
        core_x = cx + R * (0.12 * math.cos(sp.ring_phase) - 0.12)
        core_y = cy + R * (0.085 * math.sin(sp.ring_phase) - 0.08)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        p.setOpacity(min(1.0, 0.45 + 0.7 * glow))
        p.drawPixmap(QRectF(core_x - cs, core_y - cs, 2 * cs, 2 * cs), core, QRectF(core.rect()))
        p.setOpacity(1.0)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        # --- ободок ---
        p.setBrush(Qt.BrushStyle.NoBrush)
        rim = QConicalGradient(QPointF(cx, cy), math.degrees(sp.ring_phase) + 105)
        rim.setColorAt(0.0, QColor(*bright, 70))
        rim.setColorAt(0.20, QColor(*bright, int(135 + 105 * glow)))
        rim.setColorAt(0.40, QColor(*mid, 68))
        rim.setColorAt(0.67, QColor(*bright, int(87 + 70 * glow)))
        rim.setColorAt(1.0, QColor(*bright, 70))
        p.setPen(QPen(QBrush(rim), 2.0))
        p.drawEllipse(QPointF(cx, cy), R, R)
        p.setPen(self._pen(mid, 0.20 + 0.24 * glow, 1.0))
        p.drawEllipse(QPointF(cx, cy), R * 1.045, R * 1.045)

        # --- HUD: деления, дуги, кольцо «обработки» ---
        ticks = QPen(QColor(*mid, int(40 + 55 * glow)), 1.8)
        ticks.setDashPattern([0.35, 3.2])
        ticks.setDashOffset(sp.arc_phase * 14.0)
        p.setPen(ticks)
        p.drawEllipse(QPointF(cx, cy), R * 1.26, R * 1.26)
        arc_pen = QPen(QColor(*bright, int(110 + 120 * glow)), 2.4)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(arc_pen)
        arc_rect = QRectF(cx - R * 1.40, cy - R * 1.40, 2.8 * R, 2.8 * R)
        deg = math.degrees(sp.arc_phase)
        for base, span, speed in ((0.0, 63.0, 1.0), (145.0, 35.0, -1.0), (245.0, 21.0, 1.0)):
            p.drawArc(arc_rect, int((base + deg * speed) * 16) % (360 * 16), int(span * 16))
        if sp.fx_think > 0.03:
            seg = QPen(QColor(*bright, int(210 * sp.fx_think)), 3.4)
            seg.setDashPattern([2.6, 2.6])
            seg.setDashOffset(-sp.arc_phase * 9.0)
            p.setPen(seg)
            p.drawEllipse(QPointF(cx, cy), R * 1.13, R * 1.13)

        # --- аудио-кольцо (слушаю / говорю) ---
        if audio > 0.03:
            noise = 0.5 + 0.5 * np.sin(_THETA * 3.0 + sp.wave_phase * 2.0) * np.sin(_THETA * 5.0 - sp.wave_phase * 1.3)
            length = R * (0.035 + 0.20 * min(1.0, sp.level * 1.25) * noise) * audio
            r_in = R * 1.10
            bars = [QLineF(cx + r_in * c, cy + r_in * s_, cx + (r_in + ln) * c, cy + (r_in + ln) * s_)
                    for c, s_, ln in zip(_COS.tolist(), _SIN.tolist(), length.tolist())]
            p.setPen(self._pen(bright, 0.85 * audio, 2.4))
            p.drawLines(bars)

        # --- волны ---
        for age in sp.ripples:
            rr = R * (1.0 + 0.6 * age)
            p.setPen(self._pen(bright, 0.55 * (1.0 - age) * max(audio, 0.4), 2.0))
            p.drawEllipse(QPointF(cx, cy), rr, rr)

        # --- орбитальные кольца, ближние половины + спутники ---
        p.setPen(self._pen(bright, 0.50 + 0.40 * glow, 1.8))
        p.drawArc(rect1, 180 * 16, 180 * 16)
        p.save()
        p.translate(cx, cy)
        p.rotate(ring_angle)
        p.setPen(self._pen(bright, 0.40 + 0.35 * glow, 1.6))
        p.drawArc(rect2, 180 * 16, 180 * 16)
        p.restore()
        p.setPen(Qt.PenStyle.NoPen)
        s1 = sp.ring_phase
        p.setBrush(QColor(*theme.WHITE, 235 if math.sin(s1) >= 0 else 110))
        p.drawEllipse(QPointF(cx + rx1 * math.cos(s1), cy + ry1 * math.sin(s1)), 3.8, 3.8)
        for index in range(1, 8):
            phase = s1 - 0.037 * index
            radius = 3.2 - index * 0.30
            p.setBrush(QColor(*bright, int(140 * (1 - index / 8.0) ** 2)))
            p.drawEllipse(QPointF(cx + rx1 * math.cos(phase), cy + ry1 * math.sin(phase)), radius, radius)
        s2 = -sp.ring_phase
        a = math.radians(ring_angle)
        x2, y2 = rx2 * math.cos(s2), ry2 * math.sin(s2)
        p.setBrush(QColor(*bright, 235 if math.sin(s2) >= 0 else 110))
        p.drawEllipse(QPointF(cx + x2 * math.cos(a) - y2 * math.sin(a),
                              cy + x2 * math.sin(a) + y2 * math.cos(a)), 3.0, 3.0)
        if cfg.winter:
            if self._winter_hat is None:
                self._winter_hat = sphere_hat()
            hat = self._winter_hat
            width = R * 1.86
            p.drawPixmap(QRectF(cx - width * .56, max(0.0, cy - R * 1.64),
                                width, width * hat.height() / hat.width()),
                         hat, QRectF(hat.rect()))
        p.end()
        self.last_paint_ms = (perf_counter() - t0) * 1000.0
