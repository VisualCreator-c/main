"""Provider-independent current weather client; Open-Meteo is the initial backend.

The public Open-Meteo endpoint is for non-commercial use. Commercial distributions must
configure the licensed customer endpoint and API key through environment variables.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
CURRENT_FIELDS = ",".join((
    "temperature_2m", "relative_humidity_2m", "apparent_temperature", "is_day", "precipitation",
    "rain", "showers", "snowfall", "weather_code", "cloud_cover", "pressure_msl",
    "wind_speed_10m", "wind_direction_10m", "wind_gusts_10m",
))

# WMO weather interpretation codes (WMO-No. 306). The same codes are returned by Open-Meteo.
_CONDITIONS: dict[int, tuple[str, str]] = {
    0: ("ясно", "clear"), 1: ("преимущественно ясно", "mainly clear"),
    2: ("переменная облачность", "partly cloudy"), 3: ("пасмурно", "overcast"),
    45: ("туман", "fog"), 48: ("изморозевый туман", "depositing rime fog"),
    51: ("небольшая морось", "light drizzle"), 53: ("морось", "moderate drizzle"),
    55: ("сильная морось", "dense drizzle"), 56: ("слабая ледяная морось", "light freezing drizzle"),
    57: ("сильная ледяная морось", "dense freezing drizzle"),
    61: ("небольшой дождь", "slight rain"), 63: ("умеренный дождь", "moderate rain"),
    65: ("сильный дождь", "heavy rain"), 66: ("слабый ледяной дождь", "light freezing rain"),
    67: ("сильный ледяной дождь", "heavy freezing rain"),
    71: ("небольшой снег", "slight snow fall"), 73: ("умеренный снег", "moderate snow fall"),
    75: ("сильный снег", "heavy snow fall"), 77: ("снежные зёрна", "snow grains"),
    80: ("небольшой ливень", "slight rain showers"), 81: ("ливень", "moderate rain showers"),
    82: ("сильный ливень", "violent rain showers"), 85: ("слабый снежный заряд", "slight snow showers"),
    86: ("сильный снежный заряд", "heavy snow showers"), 95: ("гроза", "thunderstorm"),
    96: ("гроза с небольшим градом", "thunderstorm with slight hail"),
    99: ("гроза с сильным градом", "thunderstorm with heavy hail"),
}


class WeatherError(RuntimeError):
    """A safe, user-presentable weather provider error."""


class WeatherLocationNotFound(WeatherError):
    pass


class WeatherNetworkError(WeatherError):
    pass


class WeatherProvider(Protocol):
    """Provider contract for current weather; implementations may use local or remote data."""

    def current(self, location: str) -> dict[str, Any]: ...


@dataclass(frozen=True)
class WeatherLocation:
    name: str
    latitude: float
    longitude: float
    country: str = ""
    admin1: str = ""
    timezone: str = ""


HttpGet = Callable[[str, Mapping[str, str], float], Mapping[str, Any]]


def _http_get_json(url: str, params: Mapping[str, str], timeout: float) -> Mapping[str, Any]:
    target = f"{url}?{urlencode(params)}"
    req = Request(target, headers={"User-Agent": "JarvisAI/Stage-5.0.1", "Accept": "application/json"})
    try:
        with urlopen(req, timeout=timeout) as response:
            if response.status != 200:
                raise WeatherNetworkError(f"Weather provider returned HTTP {response.status}")
            raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise WeatherNetworkError("Weather response is too large")
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise WeatherNetworkError("Weather provider returned invalid JSON")
        if data.get("error"):
            raise WeatherNetworkError(str(data.get("reason") or "Weather provider error"))
        return data
    except HTTPError as exc:
        raise WeatherNetworkError(f"Weather provider returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WeatherNetworkError(f"Weather service is unavailable ({type(exc).__name__})") from exc


class OpenMeteoProvider:
    """Open-Meteo current weather with geocoding and a short per-city cache."""

    def __init__(self, http_get: HttpGet | None = None, *, geocoding_url: str | None = None,
                 forecast_url: str | None = None, api_key: str | None = None,
                 timeout: float = 7.0, cache_seconds: float = 600.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._get = http_get or _http_get_json
        self._geocoding_url = geocoding_url or os.getenv("JARVISAI_WEATHER_GEOCODING_URL", GEOCODING_URL)
        self._forecast_url = forecast_url or os.getenv("JARVISAI_WEATHER_FORECAST_URL", FORECAST_URL)
        self._api_key = api_key if api_key is not None else os.getenv("JARVISAI_WEATHER_API_KEY", "")
        self._timeout = max(1.0, min(float(timeout), 12.0))
        self._cache_seconds = max(0.0, float(cache_seconds))
        self._clock = clock
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def current(self, location: str) -> dict[str, Any]:
        city = " ".join(str(location or "").strip().split())
        if not city:
            raise WeatherLocationNotFound("Укажите город или задайте город по умолчанию в настройках")
        if len(city) > 100 or any(ord(ch) < 32 for ch in city):
            raise WeatherLocationNotFound("Некорректное название города")
        key = city.casefold()
        now = self._clock()
        with self._lock:
            cached = self._cache.get(key)
            if cached and now - cached[0] < self._cache_seconds:
                return dict(cached[1])
        place = self._geocode(city)
        params = {
            "latitude": str(place.latitude), "longitude": str(place.longitude),
            "current": CURRENT_FIELDS, "timezone": "auto", "wind_speed_unit": "kmh",
            "temperature_unit": "celsius", "precipitation_unit": "mm",
        }
        if self._api_key:
            params["apikey"] = self._api_key
        payload = self._get(self._forecast_url, params, self._timeout)
        current = payload.get("current") if isinstance(payload, Mapping) else None
        if not isinstance(current, Mapping) or "temperature_2m" not in current:
            raise WeatherNetworkError("Weather provider returned no current conditions")
        code = int(current.get("weather_code", -1))
        condition_ru, condition_en = _CONDITIONS.get(code, ("условия не определены", "conditions unavailable"))
        result: dict[str, Any] = {
            "location": place.name, "country": place.country, "region": place.admin1,
            "latitude": place.latitude, "longitude": place.longitude,
            "temperature_c": _number(current.get("temperature_2m")),
            "feels_like_c": _number(current.get("apparent_temperature")),
            "humidity_percent": _number(current.get("relative_humidity_2m")),
            "precipitation_mm": _number(current.get("precipitation")),
            "wind_speed_kmh": _number(current.get("wind_speed_10m")),
            "wind_direction_deg": _number(current.get("wind_direction_10m")),
            "weather_code": code, "condition_ru": condition_ru, "condition_en": condition_en,
            "observed_at": str(current.get("time", "")),
            "timezone": str(payload.get("timezone", place.timezone) or place.timezone),
            "source": "Open-Meteo", "source_url": "https://open-meteo.com/",
        }
        with self._lock:
            self._cache[key] = (now, dict(result))
        return result

    def _geocode(self, city: str) -> WeatherLocation:
        results = None
        for query in _location_query_variants(city):
            geocode_params = {"name": query, "count": "1", "language": "ru", "format": "json"}
            if self._api_key:
                geocode_params["apikey"] = self._api_key
            payload = self._get(self._geocoding_url, geocode_params, self._timeout)
            results = payload.get("results") if isinstance(payload, Mapping) else None
            if isinstance(results, list) and results:
                break
        if not isinstance(results, list) or not results:
            raise WeatherLocationNotFound(f"Город не найден: {city}")
        first = results[0]
        try:
            return WeatherLocation(
                name=str(first["name"]), latitude=float(first["latitude"]), longitude=float(first["longitude"]),
                country=str(first.get("country", "")), admin1=str(first.get("admin1", "")),
                timezone=str(first.get("timezone", "")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise WeatherNetworkError("Weather geocoding response is invalid") from exc


def _location_query_variants(city: str) -> tuple[str, ...]:
    """Try common Russian locative forms (e.g. «в Курске» -> «Курск») after the exact name."""
    candidates = [city]
    words = city.split()
    converted = []
    endings = (("бурге", "бург"), ("ске", "ск"), ("цке", "цк"), ("же", "ж"),
               ("ге", "г"), ("не", "н"), ("ре", "ра"), ("ле", "ла"),
               ("ве", "ва"), ("и", "ь"))
    for word in words:
        low = word.casefold()
        replacement = word
        for ending, target in endings:
            if low.endswith(ending) and len(word) > len(ending):
                replacement = word[:-len(ending)] + target
                break
        converted.append(replacement)
    normalized = " ".join(converted)
    if normalized.casefold() != city.casefold():
        candidates.append(normalized)
    # Remove a terminal case ending for compound locations not covered above.
    stripped = " ".join(w[:-1] if len(w) > 3 and w.casefold().endswith("е") else w for w in words)
    if stripped.casefold() not in {c.casefold() for c in candidates}:
        candidates.append(stripped)
    return tuple(candidates)


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return None
