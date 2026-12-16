"""Геометрия голографической сферы: точки на сфере, вращение, проекция, окружности."""
from __future__ import annotations

import numpy as np

GOLDEN_ANGLE = np.pi * (3.0 - np.sqrt(5.0))


def fibonacci_sphere(n: int) -> np.ndarray:
    """n почти равномерных точек на единичной сфере, форма (n, 3). Полюса лежат на оси Y,
    поэтому вращение вокруг Y выглядит как вращение глобуса."""
    if n <= 0:
        return np.zeros((0, 3))
    i = np.arange(n) + 0.5
    z = 1.0 - 2.0 * i / n
    r = np.sqrt(np.maximum(0.0, 1.0 - z * z))
    theta = GOLDEN_ANGLE * i
    return np.stack([r * np.cos(theta), z, r * np.sin(theta)], axis=1)   # полюса — на оси Y


def rotation_matrix(yaw: float, tilt: float) -> np.ndarray:
    """Поворот вокруг вертикали (yaw), затем наклон оси к зрителю (tilt)."""
    cy, sy = np.cos(yaw), np.sin(yaw)
    ct, st = np.cos(tilt), np.sin(tilt)
    ry = np.array([[cy, 0.0, sy], [0.0, 1.0, 0.0], [-sy, 0.0, cy]])
    rx = np.array([[1.0, 0.0, 0.0], [0.0, ct, -st], [0.0, st, ct]])
    return rx @ ry


def project(points: np.ndarray, rot: np.ndarray, cx: float, cy: float, radius: float
            ) -> tuple[np.ndarray, np.ndarray]:
    """Ортографическая проекция. Возвращает (xy в пикселях, глубина −1..1; +1 — к зрителю)."""
    p = points @ rot.T
    xy = np.empty((len(p), 2))
    xy[:, 0] = cx + p[:, 0] * radius
    xy[:, 1] = cy - p[:, 1] * radius
    return xy, p[:, 2]


def circle_points(axis: np.ndarray, n: int, phase: float = 0.0) -> np.ndarray:
    """n точек большой окружности, перпендикулярной оси axis, форма (n, 3)."""
    a = np.asarray(axis, dtype=float)
    a = a / np.linalg.norm(a)
    helper = np.array([0.0, 0.0, 1.0]) if abs(a[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = np.cross(a, helper)
    u /= np.linalg.norm(u)
    v = np.cross(a, u)
    t = np.linspace(0.0, 2.0 * np.pi, n, endpoint=False) + phase
    return np.outer(np.cos(t), u) + np.outer(np.sin(t), v)


def depth_to_alpha(depth: np.ndarray, back: float = 0.18, front: float = 1.0) -> np.ndarray:
    """Дальняя сторона тусклее, ближняя ярче."""
    return back + (front - back) * (depth + 1.0) * 0.5


def latitude_circle(lat_rad: float, n: int) -> np.ndarray:
    """Малая окружность на широте lat_rad (ось Y — полюса), форма (n, 3)."""
    t = np.linspace(0.0, 2.0 * np.pi, n, endpoint=False)
    c, s_ = np.cos(lat_rad), np.sin(lat_rad)
    return np.stack([c * np.cos(t), np.full(n, s_), c * np.sin(t)], axis=1)


def nearest_edges(points: np.ndarray, k: int = 3) -> np.ndarray:
    """Рёбра «паутины»: каждая точка соединена с k ближайшими. Уникальные пары (i<j), форма (m, 2)."""
    n = len(points)
    if n < 2 or k < 1:
        return np.zeros((0, 2), dtype=int)
    k = min(k, n - 1)
    sim = points @ points.T                 # для единичных векторов: больше — ближе
    np.fill_diagonal(sim, -2.0)
    idx = np.argpartition(-sim, k - 1, axis=1)[:, :k]
    pairs = {(min(i, int(j)), max(i, int(j))) for i in range(n) for j in idx[i]}
    return np.array(sorted(pairs), dtype=int)
