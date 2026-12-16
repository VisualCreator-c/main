# Stage 5.0.1 — Time and Weather Tools

## Implemented

- `system.time`: returns the computer's local wall-clock time, date, weekday, timezone name and UTC offset. It requires no network connection.
- `web.weather`: resolves a city and retrieves current conditions through the provider interface in `jarvisai.system.weather`. The initial provider is Open-Meteo.
- Direct NLU rules keep time questions separate from `system.info`, and route Russian/English weather questions to `web.weather`.
- Russian locative city forms commonly produced by speech recognition (for example, `в Курске`) are tried as normalized geocoding variants.
- A default weather city can be configured in Settings. If no city is stated and no default is configured, Jarvis asks for a city rather than guessing.
- Weather responses include temperature, apparent temperature, condition, wind, humidity, optional precipitation and the provider's observation time. The structured result retains the provider/source URL.
- Weather provider responses are cached in memory for 10 minutes. Network requests have bounded timeouts and response size limits.

## Example commands

Russian:

- «Джарвис, сколько времени?»
- «Который час?»
- «Какое сегодня число?»
- «Какая сейчас погода?» (uses the default city)
- «Какая погода в Курске?»
- «Погода в Москве сейчас»

English:

- “Jarvis, what time is it?”
- “What's today's date?”
- “What's the weather in London?”

## Configuration

Set the default city under **Settings → Default city for weather**. Leave it empty to have Jarvis request a city each time.

The provider is replaceable through the `WeatherProvider` protocol. Open-Meteo can be configured with environment variables:

- `JARVISAI_WEATHER_GEOCODING_URL`
- `JARVISAI_WEATHER_FORECAST_URL`
- `JARVISAI_WEATHER_API_KEY`

Do not put API keys in source code, the executable, or distribution archives.

## Commercial distribution and attribution

The default public Open-Meteo endpoints are for non-commercial use. JarvisAI plans to offer paid subscriptions, so the public endpoint must be treated as development/personal-use only. Before commercial distribution, obtain an appropriate Open-Meteo commercial licence and configure the licensed customer endpoints and API key, or replace the provider with another commercially licensed weather service. Follow the provider's attribution requirements; the structured result includes `source` and `source_url` so the UI can display attribution.

No network calls are made in automated weather tests: HTTP responses are injected as fakes. Actual live weather retrieval requires internet access and was not exercised in the isolated build environment.
