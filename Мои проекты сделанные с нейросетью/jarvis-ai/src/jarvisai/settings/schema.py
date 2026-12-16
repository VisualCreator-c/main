"""Схема настроек и устойчивое сохранение (атомарная запись, миграции, защита от мусора)."""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, TypeVar

from jarvisai.context_testing.gate import developer_context_enabled
from jarvisai.settings.custom_themes import CustomThemes, color_code

log = logging.getLogger(__name__)
MIN_DEV_CONTEXT, MAX_DEV_CONTEXT = 4_000, 2**31 - 1  # Qt spinbox and llama.cpp CLI integer range
ACCENT_PRESETS = ("blue", "violet", "teal", "amber")
MIN_SNOW_DENSITY, MAX_SNOW_DENSITY = 25, 200
SCHEMA_VERSION = 2          # 2: добавлен блок developer (временный LLM Context Testing)
T = TypeVar("T")


@dataclass
class GeneralSettings:
    language: str = "ru"                 # "ru" | "en"
    setup_completed: bool = False
    autostart: bool = False              # HKCU\...\Run, без прав администратора
    start_minimized: bool = False
    close_to_tray: bool = True
    voice_control_enabled: bool = True
    master_volume: float = 0.8           # 0..1, нижний ползунок: общая громкость приложения (звуки, позже голос)
    working_directory: str = ""         # пусто = домашняя папка пользователя; используется файловыми командами
    weather_default_location: str = ""  # город для команды «какая сейчас погода» без явного города


@dataclass
class VoiceSettings:
    mic_device: str | None = None        # None — устройство по умолчанию
    output_device: str | None = None
    stt_language: str = "auto"           # "auto" | "ru" | "en"
    mic_sensitivity: float = 0.65        # 0..1; default tuned for quieter wake-word speech
    wake_word_enabled: bool = True
    wake_threshold: float = 0.32          # 0..1; tuned for quieter wake-word speech
    hotkey: str = "Ctrl+Alt+J"
    tts_voice: str | None = None  # Legacy preference until a language is configured.
    tts_voice_ru: str | None = None
    tts_voice_en: str | None = None

    def preferred_voice(self, lang: str) -> str | None:
        selected = self.tts_voice_ru if lang == "ru" else self.tts_voice_en
        return self.tts_voice if selected is None else selected or None

    tts_rate: float = 1.0                # 0.5..2.0
    tts_volume: float = 0.8              # 0..1


@dataclass
class AppearanceSettings:
    ui_scale: int = 100                 # 80..150 percent; applied before QApplication
    glow_intensity: float = 0.7          # 0..1
    animation_speed: float = 1.0         # 0.25..2.0
    digital_rain: bool = True
    particles: bool = True
    panel_opacity: float = 0.6           # 0..1
    theme: str = "dark"
    accent: str = "blue"
    sphere_color: str = ""
    sphere_scale: int = 100
    custom_themes: CustomThemes = field(default_factory=CustomThemes)
    winter_theme: bool = True
    winter_snow: bool = True
    winter_snow_density: int = 100


@dataclass
class PerformanceSettings:
    eco_mode: bool = False
    fps_limit: int = 30                  # 10..120
    animation_intensity: float = 1.0     # 0..1; 0 — анимации выключены
    llm_device: str = "cpu"              # "cpu" | "gpu" | "hybrid"
    adaptive_fps: bool = True            # в простое (без мыши и событий) — меньше кадров, меньше CPU


@dataclass
class ChatSettings:
    model_id: str = "jarvis-nano"
    custom_model_path: str = ""
    request_timeout: int = 120
    quantization: str = "default"
    context_tokens: int = 0  # zero selects a window automatically


@dataclass
class SoundSettings:
    enabled: bool = True                 # звуки интерфейса (не голос ассистента)
    hover: bool = False                  # тихий звук при наведении
    interface_volume: float = 1.0        # множитель громкости интерфейса, независимо от TTS


@dataclass
class ContextSettings:
    core_context: int = 28_000           # реальные допустимые значения задаёт licensing.tiers
    llm_context: int = 32_000
    llm_kv_cache_type: str = "f16"       # "f16" | "q8_0" | "q4_0"


@dataclass
class DeveloperSettings:
    """TEMPORARY developer-only state. Ignored and reset to 0 by sanitize() unless the build channel allows it."""
    llm_context_override: int = 0        # 0 = use the ordinary chat context preference
    last_working_context: int = 0        # last override that actually started a model successfully


@dataclass
class AppSettings:
    version: int = SCHEMA_VERSION
    general: GeneralSettings = field(default_factory=GeneralSettings)
    voice: VoiceSettings = field(default_factory=VoiceSettings)
    appearance: AppearanceSettings = field(default_factory=AppearanceSettings)
    performance: PerformanceSettings = field(default_factory=PerformanceSettings)
    context: ContextSettings = field(default_factory=ContextSettings)
    chat: ChatSettings = field(default_factory=ChatSettings)
    sounds: SoundSettings = field(default_factory=SoundSettings)
    developer: DeveloperSettings = field(default_factory=DeveloperSettings)

    def sanitize(self) -> None:
        """Приводит значения к допустимым диапазонам."""
        def clamp(v: float, lo: float, hi: float, default: float = 0) -> float:
            if isinstance(v, float) and not math.isfinite(v):
                return default
            return max(lo, min(hi, v))
        g, v, a, p, c = self.general, self.voice, self.appearance, self.performance, self.context
        a.ui_scale = int(clamp(a.ui_scale, 80, 150))
        a.sphere_color = color_code(a.sphere_color) or ""
        a.sphere_scale = int(clamp(a.sphere_scale, 70, 110))
        a.winter_snow_density = int(clamp(a.winter_snow_density, MIN_SNOW_DENSITY, MAX_SNOW_DENSITY))
        if a.theme not in ("light", "dark"):
            a.theme = "dark"
        if a.accent not in ACCENT_PRESETS:
            a.accent = "blue"
        self.sounds.interface_volume = clamp(self.sounds.interface_volume, 0.0, 1.0, SoundSettings.interface_volume)
        g.master_volume = clamp(g.master_volume, 0.0, 1.0, GeneralSettings.master_volume)
        if not isinstance(g.working_directory, str):
            g.working_directory = ""
        g.working_directory = g.working_directory.strip()
        if not isinstance(g.weather_default_location, str):
            g.weather_default_location = ""
        g.weather_default_location = g.weather_default_location.strip()[:100]
        if g.language not in ("ru", "en"):
            g.language = "ru"
        if v.stt_language not in ("auto", "ru", "en"):
            v.stt_language = "auto"
        v.mic_sensitivity = clamp(v.mic_sensitivity, 0.0, 1.0, VoiceSettings.mic_sensitivity)
        v.wake_threshold = clamp(v.wake_threshold, 0.0, 1.0, VoiceSettings.wake_threshold)
        v.tts_rate = clamp(v.tts_rate, 0.5, 2.0, VoiceSettings.tts_rate)
        v.tts_volume = clamp(v.tts_volume, 0.0, 1.0, VoiceSettings.tts_volume)
        a.glow_intensity = clamp(a.glow_intensity, 0.0, 1.0, AppearanceSettings.glow_intensity)
        a.animation_speed = clamp(a.animation_speed, 0.25, 2.0, AppearanceSettings.animation_speed)
        a.panel_opacity = clamp(a.panel_opacity, 0.0, 1.0, AppearanceSettings.panel_opacity)
        p.fps_limit = int(clamp(p.fps_limit, 10, 120))
        p.animation_intensity = clamp(p.animation_intensity, 0.0, 1.0, PerformanceSettings.animation_intensity)
        if p.llm_device not in ("cpu", "gpu", "hybrid"):
            p.llm_device = "cpu"
        if c.llm_kv_cache_type not in ("f16", "q8_0", "q4_0"):
            c.llm_kv_cache_type = "f16"
        if not isinstance(self.chat.model_id, str) or self.chat.model_id not in {
            "jarvis-nano", "jarvis-lite", "jarvis-pro", "jarvis-ultra", "custom-gguf"
        } or (self.chat.model_id == "custom-gguf" and not self.chat.custom_model_path):
            self.chat.model_id = "jarvis-nano"
        if self.chat.quantization not in ("default", "Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0"):
            self.chat.quantization = "default"
        context_tokens = self.chat.context_tokens
        if type(context_tokens) is not int or (context_tokens != 0 and not 4000 <= context_tokens <= 256_000):
            self.chat.context_tokens = 0
        self.chat.request_timeout = int(clamp(self.chat.request_timeout, 10, 300))
        d = self.developer
        for name in ("llm_context_override", "last_working_context"):
            value = getattr(d, name)
            if (not developer_context_enabled() or isinstance(value, bool) or not isinstance(value, int)
                    or not MIN_DEV_CONTEXT <= value <= MAX_DEV_CONTEXT):
                setattr(d, name, 0)


def _compatible(default: Any, value: Any) -> tuple[bool, Any]:
    if default is None:
        return (isinstance(value, str) or value is None), value
    if isinstance(default, bool):
        return isinstance(value, bool), value
    if isinstance(default, int):
        return (isinstance(value, int) and not isinstance(value, bool)), value
    if isinstance(default, float):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return False, default
        try:
            number = float(value)
        except OverflowError:
            return False, default
        return math.isfinite(number), number
    if isinstance(default, str):
        return isinstance(value, str), value
    return False, value


def _build(cls: type[T], data: Any) -> T:
    """Строит dataclass из словаря: неизвестные ключи игнорируются, значения неверного
    типа заменяются значениями по умолчанию."""
    if cls is CustomThemes:
        return CustomThemes.from_data(data)
    base = cls()
    if not isinstance(data, dict):
        return base
    for f in fields(base):  # type: ignore[arg-type]
        dv = getattr(base, f.name)
        if f.name not in data:
            continue
        if is_dataclass(dv):
            setattr(base, f.name, _build(type(dv), data[f.name]))
        else:
            ok, val = _compatible(dv, data[f.name])
            if ok:
                setattr(base, f.name, val)
    return base


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> AppSettings:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return AppSettings()
        except (OSError, ValueError):
            self._backup_corrupted()
            return AppSettings()
        settings = _build(AppSettings, raw)
        appearance = raw.get("appearance") if isinstance(raw, dict) else None
        # Existing profiles from before the seasonal switch used the standard appearance.
        if isinstance(appearance, dict) and appearance and "winter_theme" not in appearance:
            settings.appearance.winter_theme = False
        # Миграция v1 -> v2: блок "developer" отсутствовал, _build подставил значения по умолчанию;
        # остальные настройки не затрагиваются.
        settings.version = SCHEMA_VERSION
        settings.sanitize()
        return settings

    def save(self, settings: AppSettings) -> None:
        settings.sanitize()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._path.parent,
                                             prefix=f".{self._path.name}.", suffix=".tmp", delete=False) as fh:
                tmp = Path(fh.name)
                json.dump(asdict(settings), fh, ensure_ascii=False, indent=2, allow_nan=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self._path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def claim_subscription_expiry(self, issuer: str | None, license_id: str, expires_at: int | None) -> bool:
        """Create a notice marker once across instances, independently of settings writes."""
        period = json.dumps((issuer, license_id, expires_at)).encode("utf-8")
        marker = self._path.with_name(f"{self._path.stem}-subscription-notices") / hashlib.sha256(period).hexdigest()
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch(exist_ok=False)
        except FileExistsError:
            return False
        except OSError:
            log.exception("could not record the subscription expiry notice")
        return True

    def _backup_corrupted(self) -> None:
        try:
            self._path.replace(self._path.with_name(f"settings.corrupt-{int(time.time())}.json"))
        except OSError:
            log.warning("could not back up corrupted settings", exc_info=True)
