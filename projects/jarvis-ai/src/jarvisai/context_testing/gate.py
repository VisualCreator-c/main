"""Single decision point: is the developer-only context override allowed in THIS build?

Fail-closed: anything other than the literal channel ``development`` means production. The environment can
only switch the feature OFF in a development build, never ON in a production build.
"""
from __future__ import annotations

import os

from jarvisai import build_flags

DEVELOPMENT = "development"
PRODUCTION = "production"
_OFF_VALUES = {"0", "off", "false", "no"}


def build_channel() -> str:
    value = getattr(build_flags, "BUILD_CHANNEL", PRODUCTION)
    return value if value == DEVELOPMENT else PRODUCTION


def developer_context_enabled() -> bool:
    if build_channel() != DEVELOPMENT:
        return False
    if os.environ.get("JARVISAI_DEVELOPER_TOOLS", "").strip().lower() in _OFF_VALUES:
        return False
    return True
