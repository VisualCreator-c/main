"""Заглушка PySide6 для среды, где Qt не установлен. Ловит ошибки В НАШЕМ коде
(импорты, имена, сигнатуры наших функций, падения конструкторов), но НЕ проверяет
реальный API Qt и ничего не рисует. С настоящим PySide6 тест использует его."""
from __future__ import annotations

import sys
import types


class _Meta(type):
    """Атрибуты КЛАССА (QPainter.RenderHint, Qt.AlignmentFlag…) тоже возвращают заглушки."""

    def __getattr__(cls, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        return Stub()


class Stub(metaclass=_Meta):
    def __init__(self, *a, **k) -> None:
        pass

    def __getattr__(self, name: str):
        if name.startswith("_"):          # приватные атрибуты Qt не использует → опечатки в наших полях видны
            raise AttributeError(name)
        return Stub()

    def __call__(self, *a, **k):
        return Stub()

    def _op(self, *a):
        return Stub()

    # базовые обработчики событий: нужны для super().xxxEvent(...) в наших подклассах
    def showEvent(self, e): pass
    hideEvent = resizeEvent = changeEvent = closeEvent = enterEvent = leaveEvent = showEvent
    mousePressEvent = mouseReleaseEvent = mouseDoubleClickEvent = showEvent

    __or__ = __ror__ = __and__ = __add__ = __radd__ = __sub__ = __rsub__ = _op
    __mul__ = __rmul__ = __truediv__ = __rtruediv__ = __neg__ = _op

    def __lt__(self, o): return False
    __le__ = __gt__ = __ge__ = __lt__

    def __abs__(self): return 0.5
    def __bool__(self): return True
    def __int__(self): return 1
    def __float__(self): return 1.0
    def __index__(self): return 1
    def __iter__(self): return iter(())
    def __len__(self): return 0
    def __getitem__(self, i): return Stub()


def _module(name: str) -> types.ModuleType:
    mod = types.ModuleType(name)

    def __getattr__(attr: str):
        if attr.startswith("__"):
            raise AttributeError(attr)
        if attr == "Signal":
            value = lambda *a, **k: Stub()           # noqa: E731
        elif attr == "Qt":
            value = Stub()
        else:
            value = _Meta(attr, (Stub,), {})
        setattr(mod, attr, value)
        return value

    mod.__getattr__ = __getattr__  # type: ignore[attr-defined]
    return mod


def install() -> None:
    Stub.width = lambda self: 1280     # реальные числа, чтобы наша арифметика отрисовки исполнялась
    Stub.height = lambda self: 760
    root = _module("PySide6")
    root.__path__ = []  # type: ignore[attr-defined]
    sys.modules["PySide6"] = root
    for sub in ("QtCore", "QtGui", "QtWidgets"):
        m = _module(f"PySide6.{sub}")
        sys.modules[f"PySide6.{sub}"] = m
        setattr(root, sub, m)
