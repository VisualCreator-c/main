"""Проверка лицензий сторонних компонентов (модели голоса/речи/LLM, библиотеки).

Правило проекта: в установщик и в каталог моделей попадает только то, у чего
(1) лицензия сверена с первоисточником (`verified_from_source`) и
(2) лицензия разрешает коммерческое использование и распространение.
Всё неизвестное, некоммерческое и «копилефтное» требует ручного решения.
Это не юридическая консультация — только защита от случайных ошибок.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class LicenseClass(str, Enum):
    COMMERCIAL_OK = "commercial_ok"   # допускающая: использование и распространение, сохранить уведомления
    COPYLEFT = "copyleft"             # GPL/LGPL/AGPL/MPL/…, CC BY-SA: нужен юридический разбор
    RESTRICTED = "restricted"         # NC / ND / только для исследований
    UNKNOWN = "unknown"               # не указана или не распознана


@dataclass(frozen=True)
class LicenseVerdict:
    cls: LicenseClass
    notice_required: bool
    reason: str


_ALIASES = {
    "apache-license-2.0": "apache-2.0", "apache2": "apache-2.0", "apache-2": "apache-2.0",
    "mit-license": "mit", "bsd": "bsd-3-clause", "cc0": "cc0-1.0", "cc0-1.0": "cc0-1.0",
    "cc-by-4": "cc-by-4.0", "cc-by-4.0": "cc-by-4.0",
}
_PERMISSIVE = {"apache-2.0", "mit", "bsd-2-clause", "bsd-3-clause", "isc", "zlib", "psf-2.0",
               "bsl-1.0", "cc0-1.0", "unlicense", "cc-by-4.0", "cc-by-3.0"}
_NO_NOTICE = {"cc0-1.0", "unlicense"}
_RESTRICTED_RE = re.compile(r"(^|-)(nc|nd)(-|$)|non-?commercial|research-?only")
_COPYLEFT_PREFIXES = ("gpl", "lgpl", "agpl", "mpl", "epl", "eupl", "osl", "cc-by-sa")
_UNKNOWN_WORDS = {"", "unknown", "other", "see-url", "see-source", "none", "n/a"}


def _normalize(license_id: str | None) -> str:
    if license_id is None:
        return ""
    s = re.sub(r"[\s_]+", "-", license_id.strip().lower())
    return _ALIASES.get(s, s)


def classify(license_id: str | None) -> LicenseVerdict:
    s = _normalize(license_id)
    if s in _UNKNOWN_WORDS or s.startswith("see-"):
        return LicenseVerdict(LicenseClass.UNKNOWN, True, "license not stated")
    if _RESTRICTED_RE.search(s):
        return LicenseVerdict(LicenseClass.RESTRICTED, True, "non-commercial or no-derivatives terms")
    if s.startswith(_COPYLEFT_PREFIXES):
        return LicenseVerdict(LicenseClass.COPYLEFT, True, "copyleft: legal review required")
    if s in _PERMISSIVE:
        return LicenseVerdict(LicenseClass.COMMERCIAL_OK, s not in _NO_NOTICE, "permissive")
    return LicenseVerdict(LicenseClass.UNKNOWN, True, "unrecognized license")


def may_ship(license_id: str | None, verified_from_source: bool) -> tuple[bool, str]:
    """Можно ли включать компонент в установщик/каталог для платного продукта."""
    verdict = classify(license_id)
    if not verified_from_source:
        return False, "license not verified against the primary source"
    if verdict.cls is not LicenseClass.COMMERCIAL_OK:
        return False, verdict.reason
    return True, "ok" + (" (keep license notice)" if verdict.notice_required else "")
