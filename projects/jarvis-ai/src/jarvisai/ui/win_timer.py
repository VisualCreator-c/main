"""Точное системное время для плавной анимации на Windows.

Таймер Windows по умолчанию тикает раз в ~15,6 мс — отсюда потолок ≈64 кадра/с, даже если
лимит FPS выше. timeBeginPeriod(1) поднимает разрешение до 1 мс; действует только на время
работы анимации и только на наш процесс (Windows 10 2004+).
"""
from __future__ import annotations

import ctypes
import logging
import sys

log = logging.getLogger(__name__)
_active = False


def begin_high_res_timer() -> None:
    global _active
    if sys.platform != "win32" or _active:
        return
    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
        _active = True
    except Exception:
        log.debug("timeBeginPeriod failed", exc_info=True)


def end_high_res_timer() -> None:
    global _active
    if sys.platform != "win32" or not _active:
        return
    try:
        ctypes.windll.winmm.timeEndPeriod(1)
    except Exception:
        log.debug("timeEndPeriod failed", exc_info=True)
    _active = False
