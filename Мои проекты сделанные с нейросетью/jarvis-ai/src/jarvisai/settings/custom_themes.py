"""Validation for saved appearance profiles, independent of Qt."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

CUSTOM_THEMES_FEATURE = "ui.custom_themes"
DIRECTIONS = ("vertical", "horizontal")
_HEX = re.compile(r"#[0-9a-fA-F]{6}")


def color_code(value: object) -> str | None:
    if isinstance(value, str) and _HEX.fullmatch(value):
        return value.upper()
    return None


@dataclass(frozen=True)
class CustomTheme:
    name: str
    accent: str
    colors: tuple[str, ...]
    direction: str

    @classmethod
    def from_data(cls, data: object) -> CustomTheme | None:
        if not isinstance(data, dict):
            return None
        name = data.get("name")
        accent = color_code(data.get("accent"))
        colors = data.get("colors")
        direction = data.get("direction")
        if not isinstance(name, str) or not name.strip() or not accent:
            return None
        if not isinstance(colors, (list, tuple)) or direction not in DIRECTIONS:
            return None
        valid_colors = tuple(code for value in colors if (code := color_code(value)))
        if not valid_colors:
            return None
        return cls(name.strip(), accent, valid_colors, direction)


@dataclass
class CustomThemes:
    active: str = ""
    themes: dict[str, CustomTheme] = field(default_factory=dict)

    def selected(self) -> CustomTheme | None:
        return self.themes.get(self.active)

    @classmethod
    def from_data(cls, data: object) -> CustomThemes:
        if not isinstance(data, dict):
            return cls()
        profiles = data.get("themes")
        if not isinstance(profiles, dict):
            return cls()
        themes = {
            key: profile for key, value in profiles.items()
            if isinstance(key, str) and key and (profile := CustomTheme.from_data(value))
        }
        active = data.get("active")
        return cls(active if isinstance(active, str) and active in themes else "", themes)
