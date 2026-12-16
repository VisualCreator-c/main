"""Isolated tests for local clock and weather routing/provider. No network or Windows I/O."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from jarvisai.agent.nlu import NLU
from jarvisai.agent.planner import Planner
from jarvisai.agent.responder import Responder
from jarvisai.core.types import Intent, ToolResult
from jarvisai.system.clock import local_clock_data
from jarvisai.settings.schema import AppSettings, SettingsStore
from jarvisai.system.weather import OpenMeteoProvider, WeatherLocationNotFound
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.registry import ToolRegistry


class TimeRoutingTests(unittest.TestCase):
    def setUp(self):
        self.nlu = NLU()

    def test_time_questions_never_route_to_pc_specs(self):
        phrases = (
            "сколько времени", "Джарвис, сколько сейчас времени?", "который час",
            "какое сейчас время", "what time is it", "what's the time", "current time",
            "какое сегодня число", "какой сегодня день", "какой сегодня день недели",
            "скажи сколько времени", "what's today's date",
        )
        for phrase in phrases:
            with self.subTest(phrase=phrase):
                self.assertEqual(self.nlu.parse_clause(phrase).name, "system.time")

    def test_weather_questions_extract_city(self):
        cases = (
            ("какая сейчас погода", ""),
            ("какая погада в Курске", "Курске"),
            ("погода в Курске сейчас", "Курске"),
            ("какая погода в Курске", "Курске"),
            ("Джарвис, какая сейчас погода в Курске?", "Курске"),
            ("погода на сегодня в Москве", "Москве"),
            ("what's the weather in London", "London"),
            ("weather", ""),
        )
        for phrase, city in cases:
            with self.subTest(phrase=phrase):
                intent = self.nlu.parse_clause(phrase)
                self.assertEqual(intent.name, "web.weather")
                self.assertEqual(intent.slots.get("location", ""), city)

    def test_system_specs_still_route_to_system_info(self):
        self.assertEqual(self.nlu.parse_clause("характеристики моего компьютера").name, "system.info")
        self.assertEqual(self.nlu.parse_clause("сколько оперативной памяти").name, "system.info")

    def test_planner_uses_separate_time_and_weather_tools(self):
        registry = ToolRegistry()
        register_builtin(registry, weather_provider=_FakeWeather())
        planner = Planner(registry)
        time_plan = planner.plan(self.nlu.parse_clause("сколько времени"))
        weather_plan = planner.plan(self.nlu.parse_clause("какая погода в Курске"))
        self.assertEqual(time_plan.steps[0].tool, "system.time")
        self.assertEqual(weather_plan.steps[0].tool, "web.weather")
        self.assertEqual(weather_plan.steps[0].args["location"], "Курске")


class ClockTests(unittest.TestCase):
    def test_responder_returns_time_not_pc_specs(self):
        fixed = {"time": "14:05:09", "date": "2026-11-06", "weekday_ru": "пятница",
                 "date_ru": "6 ноября 2026", "weekday_en": "Friday", "date_en": "November 6, 2026"}
        reply = Responder().success(Intent("system.time", {}, 1.0, "ru", "сколько времени"),
                                    [ToolResult.success("local_time", **fixed)], "ru")
        self.assertEqual(reply, "Сейчас 14:05.")
        self.assertNotIn("процессор", reply.casefold())

    def test_responder_returns_date_for_date_question(self):
        fixed = {"time": "14:05:09", "date": "2026-11-06", "weekday_ru": "пятница",
                 "date_ru": "6 ноября 2026", "weekday_en": "Friday", "date_en": "November 6, 2026"}
        reply = Responder().success(Intent("system.time", {}, 1.0, "ru", "какое сегодня число"),
                                    [ToolResult.success("local_time", **fixed)], "ru")
        self.assertEqual(reply, "Сегодня пятница, 6 ноября 2026.")
        en_reply = Responder().success(Intent("system.time", {}, 1.0, "en", "what day is it"),
                                       [ToolResult.success("local_time", **fixed)], "en")
        self.assertEqual(en_reply, "Today is Friday, November 6, 2026.")

    def test_default_weather_city_setting_roundtrips(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            store = SettingsStore(path)
            settings = AppSettings()
            settings.general.weather_default_location = "Курск"
            store.save(settings)
            loaded = store.load()
            self.assertEqual(loaded.general.weather_default_location, "Курск")

    def test_local_clock_is_local_and_contains_timezone(self):
        fixed = datetime(2026, 11, 6, 14, 5, 9, tzinfo=timezone.utc)
        data = local_clock_data(fixed)
        self.assertEqual(data["time"], "14:05:09")
        self.assertEqual(data["date"], "2026-11-06")
        self.assertEqual(data["timezone"], "UTC")
        self.assertEqual(data["utc_offset"], "+00:00")

    def test_clock_tool_is_registered_and_returns_data(self):
        registry = ToolRegistry()
        register_builtin(registry, weather_provider=_FakeWeather())
        spec = registry.get("system.time")
        self.assertIsNotNone(spec)
        result = spec.handler()
        self.assertTrue(result.ok)
        self.assertRegex(result.data["time"], r"^\d{2}:\d{2}:\d{2}$")


class _FakeWeather:
    def current(self, location):
        return {"location": location, "country": "Россия", "temperature_c": -2.0,
                "feels_like_c": -6.0, "humidity_percent": 80.0, "wind_speed_kmh": 14.0,
                "condition_ru": "облачно", "condition_en": "cloudy", "observed_at": "2026-11-06T14:00"}


class WeatherProviderTests(unittest.TestCase):
    def test_geocodes_oblique_kursk_and_returns_current_weather(self):
        calls = []

        def fake_get(url, params, timeout):
            calls.append((url, dict(params)))
            if "geocoding" in url:
                if params["name"] == "Курске":
                    return {"results": []}
                self.assertEqual(params["name"], "Курск")
                return {"results": [{"name": "Курск", "latitude": 51.73, "longitude": 36.19,
                                     "country": "Россия", "admin1": "Курская область",
                                     "timezone": "Europe/Moscow"}]}
            return {"current": {"temperature_2m": -2.4, "apparent_temperature": -6.0,
                                 "relative_humidity_2m": 80, "wind_speed_10m": 14,
                                 "weather_code": 3, "time": "2026-11-06T14:00"},
                    "timezone": "Europe/Moscow"}

        provider = OpenMeteoProvider(http_get=fake_get, clock=lambda: 100.0)
        data = provider.current("Курске")
        self.assertEqual(data["location"], "Курск")
        self.assertEqual(data["temperature_c"], -2.4)
        self.assertEqual(data["condition_ru"], "пасмурно")
        self.assertEqual(data["timezone"], "Europe/Moscow")
        self.assertEqual(len(calls), 3)
        # Second request is served from the local cache; no additional HTTP call.
        provider.current("Курске")
        self.assertEqual(len(calls), 3)

    def test_unknown_city_is_reported_without_fabricating_weather(self):
        provider = OpenMeteoProvider(http_get=lambda *args: {"results": []})
        with self.assertRaises(WeatherLocationNotFound):
            provider.current("ГородНесуществующий")

    def test_default_city_setting_is_used_when_command_has_no_city(self):
        registry = ToolRegistry()
        register_builtin(registry, weather_default_location="Курск", weather_provider=_FakeWeather())
        result = registry.get("web.weather").handler(location="")
        self.assertTrue(result.ok)
        self.assertEqual(result.data["location"], "Курск")

    def test_missing_default_city_returns_clear_error(self):
        registry = ToolRegistry()
        register_builtin(registry, weather_provider=_FakeWeather())
        result = registry.get("web.weather").handler(location="")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "location_required")

    def test_catalog_and_registry_stay_in_sync_and_weather_is_free(self):
        registry = ToolRegistry()
        register_builtin(registry, weather_provider=_FakeWeather())
        catalog = default_catalog()
        self.assertEqual(catalog.audit(registry), [])
        self.assertEqual(catalog.get("web.weather").min_plan.value, "free")
        self.assertEqual(catalog.get("web.weather").availability.value, "implemented")
        self.assertEqual(catalog.get("system.time").availability.value, "implemented")


if __name__ == "__main__":
    unittest.main()
