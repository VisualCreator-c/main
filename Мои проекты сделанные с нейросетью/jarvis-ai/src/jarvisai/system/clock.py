"""Локальные дата и время компьютера. Не требует сети и сторонних сервисов."""
from __future__ import annotations

from datetime import datetime
from typing import Any

_WEEKDAYS_RU = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
_MONTHS_RU = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
              "сентября", "октября", "ноября", "декабря")
_WEEKDAYS_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS_EN = ("January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December")


def local_clock_data(now: datetime | None = None) -> dict[str, Any]:
    """Return local wall-clock data with an explicit timezone/UTC offset."""
    current = now or datetime.now().astimezone()
    if current.tzinfo is None:
        current = current.astimezone()
    offset = current.strftime("%z")
    if len(offset) == 5:
        offset = f"{offset[:3]}:{offset[3:]}"
    tz = getattr(current.tzinfo, "key", None) or current.tzname() or "local time zone"
    return {
        "time": current.strftime("%H:%M:%S"),
        "date": current.strftime("%Y-%m-%d"),
        "weekday_index": current.weekday(),
        "weekday_ru": _WEEKDAYS_RU[current.weekday()],
        "date_ru": f"{current.day} {_MONTHS_RU[current.month - 1]} {current.year}",
        "weekday_en": _WEEKDAYS_EN[current.weekday()],
        "date_en": f"{_MONTHS_EN[current.month - 1]} {current.day}, {current.year}",
        "timezone": str(tz),
        "utc_offset": offset or "+00:00",
        "iso": current.isoformat(),
    }
