"""Regression coverage for optional themes and applying them through a verified plan."""
import json
import tempfile
import unittest
from pathlib import Path

from jarvisai.settings.custom_themes import CustomTheme, CustomThemes
from jarvisai.settings.schema import AppSettings, SettingsStore


class CustomThemeStoreTests(unittest.TestCase):
    def test_color_count_order_and_direction_survive_roundtrip(self):
        colors = tuple(f"#{index:06X}" for index in range(513))
        settings = AppSettings()
        settings.appearance.custom_themes = CustomThemes(
            "gradient", {"gradient": CustomTheme("Лес", "#78CAB4", colors, "horizontal"),
                         "solid": CustomTheme("Ночь", "#37ACF0", ("#123456",), "vertical")},
        )
        with tempfile.TemporaryDirectory() as folder:
            store = SettingsStore(Path(folder) / "settings.json")
            store.save(settings)
            self.assertEqual(store.load().appearance.custom_themes, settings.appearance.custom_themes)

    def test_old_config_and_bad_profiles_keep_usable_default(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            path.write_text('{"appearance":{"theme":"light","accent":"teal"}}', encoding="utf-8")
            store = SettingsStore(path)
            settings = store.load()
            self.assertEqual((settings.appearance.theme, settings.appearance.accent), ("light", "teal"))
            self.assertFalse(settings.appearance.winter_theme)
            self.assertIsNone(settings.appearance.custom_themes.selected())
            path.write_text(json.dumps({"appearance": {"custom_themes": {
                "active": "bad", "themes": {
                    "bad": {"name": "Bad", "accent": "not a color"},
                    "good": {"name": " Good ", "accent": "#aabbcc", "colors": ["#123456", 10],
                             "direction": "horizontal"},
                },
            }}}), encoding="utf-8")
            self.assertEqual(store.load().appearance.custom_themes,
                             CustomThemes("", {"good": CustomTheme("Good", "#AABBCC", ("#123456",), "horizontal")}))
