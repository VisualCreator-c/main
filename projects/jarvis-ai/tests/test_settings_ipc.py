import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from jarvisai.ipc.protocol import VOICE_FINAL, Message, decode
from jarvisai.settings.schema import AppSettings, SettingsStore


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "settings.json"
        self.store = SettingsStore(self.path)

    def test_defaults_when_missing(self):
        self.assertEqual(asdict(self.store.load()), asdict(AppSettings()))
        self.assertTrue(self.store.load().appearance.winter_theme)

    def test_roundtrip(self):
        s = AppSettings()
        s.general.language = "en"
        s.general.working_directory = str(self.dir)
        s.voice.tts_rate = 1.5
        s.voice.mic_device = "USB Mic"
        s.appearance.digital_rain = False
        s.appearance.winter_theme = False
        self.store.save(s)
        loaded = self.store.load()
        self.assertEqual(asdict(loaded), asdict(s))
        self.assertFalse((self.dir / "settings.json.tmp").exists())

    def test_corrupt_file_is_backed_up(self):
        self.path.write_text("{ not json", encoding="utf-8")
        self.assertEqual(asdict(self.store.load()), asdict(AppSettings()))
        self.assertFalse(self.path.exists())
        self.assertEqual(len(list(self.dir.glob("settings.corrupt-*.json"))), 1)

    def test_bad_types_unknown_keys_and_ranges(self):
        self.path.write_text(json.dumps({
            "general": {"language": "de", "autostart": "yes", "mystery": 1},
            "voice": {"tts_volume": 7, "tts_rate": "fast"},
            "performance": {"fps_limit": 100000},
            "future_section": {"a": 1},
        }), encoding="utf-8")
        s = self.store.load()
        self.assertEqual(s.general.language, "ru")
        self.assertFalse(s.general.autostart)
        self.assertEqual(s.voice.tts_volume, 1.0)
        self.assertEqual(s.voice.tts_rate, 1.0)
        self.assertEqual(s.performance.fps_limit, 120)

    def test_partial_file_keeps_other_defaults(self):
        self.path.write_text(json.dumps({"appearance": {"particles": False}}), encoding="utf-8")
        s = self.store.load()
        self.assertFalse(s.appearance.particles)
        self.assertTrue(s.appearance.digital_rain)

    def test_invalid_numeric_fields_recover_independently(self):
        self.path.write_text(json.dumps({
            "general": {"language": "en", "master_volume": float("nan")},
            "voice": {"tts_rate": 10**400, "mic_sensitivity": float("inf"), "tts_volume": 0.4},
        }), encoding="utf-8")
        loaded, defaults = self.store.load(), AppSettings()
        self.assertEqual(loaded.general.language, "en")
        self.assertEqual(loaded.general.master_volume, defaults.general.master_volume)
        self.assertEqual(loaded.voice.tts_rate, defaults.voice.tts_rate)
        self.assertEqual(loaded.voice.mic_sensitivity, defaults.voice.mic_sensitivity)
        self.assertEqual(loaded.voice.tts_volume, 0.4)

    def test_overlapping_saves_leave_a_complete_file(self):
        def save(i):
            settings = AppSettings()
            settings.general.working_directory = f"folder-{i}"
            settings.voice.mic_device = f"mic-{i}"
            SettingsStore(self.path).save(settings)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(save, range(12)))
        data = self.store.load()
        number = data.general.working_directory.removeprefix("folder-")
        self.assertIn(number, {str(i) for i in range(12)})
        self.assertEqual(data.voice.mic_device, f"mic-{number}")
        self.assertEqual(list(self.dir.iterdir()), [self.path])

    def test_new_defaults_and_removed_sound_keys_ignored(self):
        s = AppSettings()
        self.assertTrue(s.performance.adaptive_fps)
        self.assertTrue(s.sounds.enabled)
        self.assertFalse(s.sounds.hover)
        self.path.write_text(json.dumps({"sounds": {"volume": 5, "varied": False, "enabled": False}}), encoding="utf-8")
        loaded = self.store.load()
        self.assertFalse(hasattr(loaded.sounds, "volume"))
        self.assertFalse(hasattr(loaded.sounds, "varied"))
        self.assertFalse(loaded.sounds.enabled)

    def test_panel_opacity_can_reach_zero(self):
        self.path.write_text(json.dumps({"appearance": {"panel_opacity": 0}}), encoding="utf-8")
        self.assertEqual(self.store.load().appearance.panel_opacity, 0.0)
        self.path.write_text(json.dumps({"appearance": {"panel_opacity": -3}}), encoding="utf-8")
        self.assertEqual(self.store.load().appearance.panel_opacity, 0.0)

    def test_non_dict_json(self):
        self.path.write_text("[1,2,3]", encoding="utf-8")
        self.assertEqual(asdict(self.store.load()), asdict(AppSettings()))


class IpcTests(unittest.TestCase):
    def test_roundtrip_unicode_single_line(self):
        m = Message(VOICE_FINAL, {"text": "открой браузер\nи найди погоду", "lang": "ru"})
        raw = m.encode()
        self.assertEqual(raw.count(b"\n"), 1)
        back = decode(raw)
        self.assertEqual(back.type, VOICE_FINAL)
        self.assertEqual(back.payload["text"], "открой браузер\nи найди погоду")

    def test_malformed(self):
        for bad in (b"[]", b'{"payload": {}}', b'{"type": "x", "payload": 5}', b"not json"):
            with self.assertRaises(ValueError):
                decode(bad)


if __name__ == "__main__":
    unittest.main()
