"""Синтез звуков интерфейса. Всё генерируется формулами: нет аудиофайлов, нет вопросов лицензий,
дистрибутив не растёт. Результат детерминирован (одинаков при каждом запуске).

У каждого события несколько ВАРИАНТОВ (разная высота, тембр, интервалы): менеджер выбирает их
по очереди и не повторяет один и тот же подряд — интерфейс не «долбит» одним звуком.
Все готовые звуки — стерео float32 формы (n, 2): реверберация с разными хвостами в каналах даёт объём.
Задержки между каналами (эффект Хааса) НЕ используются: при сложении в моно (динамики ноутбука,
часть Bluetooth) они вырезали бы ноты гребенчатым фильтром.
"""
from __future__ import annotations

import threading
from functools import partial
from typing import Callable

import numpy as np

SAMPLE_RATE = 44_100
TIMER_MELODY_SECONDS = 2.4

# Широкие полосы для ступеней громкости, от матового к более яркому щелчку.
LADDER = (500, 590, 690, 810, 940, 1090, 1260, 1450)


# ---------------------------------------------------------------- примитивы
def _time(dur: float) -> np.ndarray:
    return np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE


def tone(freq: float, dur: float, decay: float | None = None, attack: float = 0.003,
         harmonics: tuple[tuple[float, float], ...] = ((1.0, 1.0),)) -> np.ndarray:
    """Затухающий тон; harmonics — пары (кратность частоты, амплитуда)."""
    t = _time(dur)
    decay = decay if decay else dur / 4.0
    env = np.minimum(1.0, t / attack) * np.exp(-t / decay)
    sig = sum(a * np.sin(2.0 * np.pi * freq * k * t) for k, a in harmonics)
    return (sig * env).astype(np.float32)


def fm_bell(freq: float, dur: float, ratio: float = 3.5, index: float = 2.5,
            decay: float | None = None, attack: float = 0.002) -> np.ndarray:
    """«Стеклянный» колокольчик: частотная модуляция, индекс модуляции затухает быстрее громкости."""
    t = _time(dur)
    decay = decay if decay else dur / 3.0
    env = np.minimum(1.0, t / attack) * np.exp(-t / decay)
    mod = index * np.exp(-t / (decay * 0.6)) * np.sin(2.0 * np.pi * freq * ratio * t)
    return (np.sin(2.0 * np.pi * freq * t + mod) * env).astype(np.float32)


def chirp(f0: float, f1: float, dur: float, attack: float = 0.01, release: float = 0.03) -> np.ndarray:
    """Экспоненциальный свип f0 → f1 (фаза — интеграл частоты, без щелчков)."""
    t = _time(dur)
    k = np.log(f1 / f0)
    phase = 2.0 * np.pi * f0 * dur / k * (np.exp(k * t / dur) - 1.0)
    env = np.minimum(1.0, t / attack) * np.minimum(1.0, (dur - t) / release)
    return (np.sin(phase) * env).astype(np.float32)


def noise_burst(dur: float, seed: int = 1) -> np.ndarray:
    n = int(dur * SAMPLE_RATE)
    raw = np.random.default_rng(seed).standard_normal(n)
    soft = np.convolve(raw, np.ones(6) / 6.0, mode="same")           # сглаживание — «воздух», а не шипение
    return (soft * np.hanning(n)).astype(np.float32)


def band_noise(dur: float, lo: float, hi: float, seed: int = 1) -> np.ndarray:
    """Шум в полосе lo…hi Гц (фильтр в частотной области, плавные края)."""
    n = max(2, int(dur * SAMPLE_RATE))
    spec = np.fft.rfft(np.random.default_rng(seed).standard_normal(n))
    f = np.maximum(np.fft.rfftfreq(n, 1.0 / SAMPLE_RATE), 1e-3)
    centre, half = np.sqrt(lo * hi), max(0.05, np.log(hi / lo) / 2.0)
    mask = np.exp(-0.5 * (np.log(f / centre) / (half / 1.4)) ** 2)
    x = np.fft.irfft(spec * mask, n)
    return (x / (float(np.max(np.abs(x))) or 1.0)).astype(np.float32)


def swoosh(dur: float, f0: float, f1: float, seed: int = 1, bands: int = 7) -> np.ndarray:
    """«Вжух»: полосовой шум, центр которого плавно идёт от f0 к f1 (вверх или вниз)."""
    n = int(dur * SAMPLE_RATE)
    t = np.arange(n) / SAMPLE_RATE
    out = np.zeros(n, dtype=np.float64)
    for i in range(bands):
        frac = i / (bands - 1)
        c = f0 * (f1 / f0) ** frac
        bump = np.exp(-0.5 * ((t - dur * (0.12 + 0.76 * frac)) / (dur * 0.17)) ** 2)
        out += band_noise(dur, c / 1.7, c * 1.7, seed + i) * bump
    out *= np.hanning(n) ** 0.5
    return (out / (float(np.max(np.abs(out))) or 1.0)).astype(np.float32)


def place(parts: list[tuple[float, np.ndarray]]) -> np.ndarray:
    """Раскладывает звуки по времени (смещение в секундах) и складывает."""
    end = max(int(off * SAMPLE_RATE) + len(x) for off, x in parts)
    out = np.zeros(end, dtype=np.float32)
    for off, x in parts:
        i = int(off * SAMPLE_RATE)
        out[i:i + len(x)] += x
    return out


def echo(x: np.ndarray, delay: float, gain: float, repeats: int) -> np.ndarray:
    d = int(delay * SAMPLE_RATE)
    out = np.zeros(len(x) + d * repeats, dtype=np.float32)
    for r in range(repeats + 1):
        out[r * d:r * d + len(x)] += x * (gain ** r)
    return out


def reverb(x: np.ndarray, decay: float = 0.09, mix: float = 0.35, tail: float = 0.25,
           seed: int = 7) -> np.ndarray:
    """Небольшая комната: свёртка с затухающим шумом (разным для L и R — отсюда объём).
    Результат — стерео (n, 2), длина = длина звука + tail."""
    n_ir = int(decay * 5.0 * SAMPLE_RATE)
    t = np.arange(n_ir) / SAMPLE_RATE
    n_out = len(x) + int(tail * SAMPLE_RATE)
    size = 1 << int(np.ceil(np.log2(len(x) + n_ir)))
    fx = np.fft.rfft(x.astype(np.float64), size)
    chans = []
    for ch in range(2):
        rng = np.random.default_rng(seed + 101 * ch)
        ir = rng.standard_normal(n_ir) * np.exp(-t / decay)
        ir = np.convolve(ir, np.ones(5) / 5.0, mode="same")           # тёмный, мягкий хвост
        ir[: int(0.003 * SAMPLE_RATE)] = 0.0
        ir /= np.sqrt(float(np.sum(ir ** 2))) or 1.0
        wet = np.fft.irfft(fx * np.fft.rfft(ir, size), size)[:n_out]
        dry = np.zeros(n_out)
        dry[: len(x)] = x
        chans.append(dry * (1.0 - 0.4 * mix) + wet * mix * 2.2)
    return np.stack(chans, axis=1).astype(np.float32)


def to_stereo(x: np.ndarray) -> np.ndarray:
    return x if x.ndim == 2 else np.stack([x, x], axis=1)


def finalize(x: np.ndarray, peak: float = 0.8) -> np.ndarray:
    """Нормировка пика и короткие входной/выходной «плавники» — без щелчков; результат — стерео."""
    x = to_stereo(x).astype(np.float32, copy=True)
    m = float(np.max(np.abs(x))) or 1.0
    x *= peak / m
    fi, fo = min(len(x), int(0.004 * SAMPLE_RATE)), min(len(x), int(0.012 * SAMPLE_RATE))
    if fi:
        x[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
    if fo:
        x[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
    return x


# Fast, aperiodic impacts: a switch's snap and a quieter body underneath.
_CLICK_ATTACK = .0018
_CLICK_DECAY = .008
_REFLECTION_DELAY = .023
_REFLECTION_GAIN = .115


def _contact(center: float, length: float, seed: int) -> np.ndarray:
    t = _time(length)
    attack = np.minimum(1.0, t / _CLICK_ATTACK)
    release = np.clip((length - t) / .009, 0.0, 1.0)
    snap = band_noise(length, center * 1.26, min(5200, center * 3.65), seed)
    body = band_noise(length, center * .40, center * 1.35, seed + 1)
    # A damped housing resonance adds a tactile body. It dies within the click.
    ring = np.sin(2 * np.pi * center * t) + .24 * np.sin(2 * np.pi * 1.81 * center * t)
    impact = (.80 * snap * np.exp(-t / _CLICK_DECAY)
              + (.42 * body + .055 * ring) * np.exp(-t / .011))
    return (impact * attack * release).astype(np.float32)


def _button_click(brightness: float, seed: int, peak: float) -> np.ndarray:
    length = .028
    t = _time(length)
    snap = band_noise(length, 1250 * brightness, min(5700, 5050 * brightness), seed)
    body = band_noise(length, 420 * brightness, 1630 * brightness, seed + 1)
    edge = band_noise(length, 1750 * brightness, 4100 * brightness, seed + 2)
    envelope = np.minimum(t / .002, 1) * np.clip((length - t) / .006, 0, 1)
    impact = envelope * (.79 * snap * np.exp(-t / .0046) + .60 * body * np.exp(-t / .0078))
    latch = envelope * edge * np.exp(-t / .004) * .26
    signal = place([(0, impact), (.006, latch)])
    return finalize(echo(signal, .019, .13, 1), peak)


def _register_button_clicks(*brightnesses: float, peak: float) -> tuple[Callable[[], np.ndarray], ...]:
    return tuple(partial(_button_click, brightness, 710 + index * 31, peak)
                 for index, brightness in enumerate(brightnesses))


def _cue(bands: tuple[float, ...], gap: float, length: float, peak: float, tail: float) -> np.ndarray:
    parts = [(index * gap, _contact(center, length, int(center * 17) + index * 41) * (.84 ** index))
             for index, center in enumerate(bands)]
    body = place(parts)
    if tail:
        air = swoosh(min(.11, gap + length), bands[0] * .65, bands[-1] * 1.35, int(bands[-1]), bands=4)
        body = place([(0, body), (0, air * .050)])
    body = echo(body, _REFLECTION_DELAY, _REFLECTION_GAIN, 2 if tail else 1)
    if tail:
        body = reverb(body, decay=.022, mix=.13, tail=tail)
    return finalize(body, peak)


def _register_clicks(*variants: tuple[float, ...], gap: float = .05, length: float = .056,
                     peak: float = .30, tail: float = 0.0) -> tuple[Callable[[], np.ndarray], ...]:
    return tuple(partial(_cue, bands, gap, min(.085, length), peak, tail) for bands in variants)


def _air(up: bool, seed: int) -> np.ndarray:
    start, end = (390, 1350) if up else (1350, 390)
    air = swoosh(.125, start, end, seed, bands=4)
    contact = _contact(920 if up else 620, .046, seed + 5)
    body = place([(0, air * .32), (.035 if up else .061, contact * .65)])
    return finalize(echo(body, .031, .11, 1), .25)


def _air_variants(up: bool, seed: int) -> tuple[Callable[[], np.ndarray], ...]:
    return tuple(partial(_air, up, seed + i) for i in range(3))


def _listen(starting: bool, variant: int) -> np.ndarray:
    low, high = ((490, 970), (525, 1050), (460, 920))[variant]
    bands = (low, high) if starting else (high, low)
    gap = .121 if starting else .060
    duration = .052
    taps = []
    for index, band in enumerate(bands):
        click = _contact(band, duration, 4001 + variant * 31 + index)
        resonance = tone(band, duration, decay=.019, attack=.004)
        taps.append((index * gap, .62 * click + .32 * resonance))
    return finalize(echo(place(taps), _REFLECTION_DELAY, .075, 1), .34 if starting else .27)


def _timer_melody(variant: int) -> np.ndarray:
    beat = 60 / 123
    tempo_notes = (659.25, 783.99, 880.0, 987.77, 1046.50)
    rhythms = ((0, 1, 2, 3, 4, 3, 4), (1, 2, 3, 1, 4, 3, 4), (2, 1, 0, 2, 3, 2, 4))
    positions = (0, .5, 1, 1.75, 2, 2.5, 3)
    parts = [(step * beat, tone(tempo_notes[note], .21, decay=.067, attack=.008,
                                harmonics=((1.0, 1.0), (2.0, .19), (3.0, .065))) * .39)
             for step, note in zip(positions, rhythms[variant], strict=True)]
    for index in range(4):
        accent = tone(185, .18, decay=.046, harmonics=((1.0, 1.0), (2.0, .23)))
        parts.append((index * beat, accent * (.41 if index % 2 == 0 else .25)))
        tick = _contact(1080, .061, 58 + index)
        parts.append(((index + .5) * beat, tick * (.14 if index % 2 == 0 else .10)))
    parts.append((0, np.zeros(int((TIMER_MELODY_SECONDS - .042) * SAMPLE_RATE), dtype=np.float32)))
    return finalize(echo(place(parts), .042, .16, 1), .36)


SOUNDS: dict[str, tuple[Callable[[], np.ndarray], ...]] = {
    "click": _register_button_clicks(.94, 1.04, .88, 1.11, peak=.27),
    "attachment_added": _register_clicks((620, 1190), (710, 1320), (550, 1060), gap=.022, length=.041, peak=.23),
    "timer_done": tuple(partial(_timer_melody, variant) for variant in range(3)),
    "hover": _register_clicks((1319,), (1175,), (1397,), (1245,), length=.035, peak=.19),
    "switch": _register_clicks((494, 587), (440, 554), (466, 622), gap=.033, peak=.24),
    "nav_home": _register_button_clicks(.91, .96, .87, .94, peak=.28),
    "nav_chat": _register_button_clicks(1.04, 1.10, 1.0, 1.07, peak=.26),
    "nav_settings": _register_button_clicks(.78, .84, .74, peak=.24),
    "nav_subscription": _register_button_clicks(1.15, 1.20, 1.10, peak=.26),
    "nav_automation": _register_button_clicks(.84, .90, .80, peak=.26),
    "toggle_on": _register_button_clicks(1.14, 1.23, 1.08, peak=.25),
    "toggle_off": _register_button_clicks(.73, .80, .67, peak=.24),
    "volume_tick": _register_clicks(*((f,) for f in LADDER), length=.068, peak=.24),
    "listen_start": tuple(partial(_listen, True, index) for index in range(3)),
    "listen_stop": tuple(partial(_listen, False, index) for index in range(3)),
    "success": _register_clicks((523, 659, 784), (466, 587, 698), (494, 622, 740), gap=.061, peak=.37),
    "error": _register_clicks((415, 311), (392, 294), (370, 277), gap=.086, length=.14, peak=.37),
    "denied": _register_clicks((349, 349), (330, 330), (370, 370), gap=.092, length=.095, peak=.28),
    "notify": _register_clicks((784, 1047), (740, 988), (831, 1109), (698, 1047, 932), gap=.083, length=.152, peak=.36, tail=.056),
    "boot": _register_clicks((392, 523, 784, 1047), (440, 659, 880, 1175), (349, 523, 698, 1047),
                             (440, 587, 784, 988),
                             gap=.066, length=.078, peak=.45, tail=.085),
    "dialog_open": _register_clicks((554, 659), (523, 622), (587, 698), gap=.037, peak=.25),
    "dialog_close": _register_clicks((554, 440), (523, 415), (587, 466), gap=.045, peak=.23),
    "menu_collapse": _air_variants(False, 61),
    "menu_expand": _air_variants(True, 65),
    "win_minimize": _register_clicks((392,), (415,), (370,), length=.090, peak=.25),
    "win_maximize": _register_clicks((392, 523), (415, 554), (370, 494), gap=.035, peak=.24),
    "win_restore": _register_clicks((523, 392), (554, 415), (494, 370), gap=.035, peak=.24),
    "chat_send": _register_clicks((554, 831), (523, 784), (587, 880), gap=.033, length=.078, peak=.25),
    "chat_answer": _register_clicks((622, 784, 932), (587, 740, 880), (554, 698, 831),
                                    gap=.056, peak=.31, tail=.045),
    "chat_error": _register_clicks((523, 349), (494, 330), (554, 370), gap=.084, peak=.29),
    "model_ready": _register_clicks((392, 587, 784), (466, 698, 932), (415, 622, 831),
                                    gap=.078, length=.17, peak=.35, tail=.052),
    "compute_change": _register_clicks((622, 784), (587, 740), (659, 831), gap=.038, length=.085, peak=.28),
    "command_panel_open": _register_clicks((622, 932), (659, 988), (587, 880), gap=.047, peak=.28),
    "command_panel_close": _register_clicks((831, 554), (880, 587), (784, 523), gap=.039, peak=.25),
    "command_send": _register_clicks((740,), (831,), (784,), (932,), length=.071, peak=.28),
    "workflow_start": _register_clicks((440, 660, 880), (494, 740, 988), (392, 587, 784),
                                      gap=.061, length=.12, peak=.33),
    "workflow_done": _register_clicks((587, 784, 1175), (523, 698, 1047), (494, 659, 988),
                                     gap=.079, length=.14, peak=.40, tail=.065),
    "workflow_error": _register_clicks((587, 440, 330), (523, 392, 294), (554, 415, 311),
                                      gap=.065, length=.13, peak=.34),
}

_cache: dict[tuple[str, int], np.ndarray] = {}
_lock = threading.Lock()


def variant_count(name: str) -> int:
    return len(SOUNDS[name])


def get(name: str, variant: int = 0) -> np.ndarray:
    """Готовый звук (float32, стерео (n, 2), 44,1 кГц); каждый вариант синтезируется один раз."""
    builders = SOUNDS[name]
    key = (name, variant % len(builders))
    with _lock:
        hit = _cache.get(key)
    if hit is None:
        hit = builders[key[1]]()          # синтез вне блокировки: параллельный прогрев не стопорит UI
        with _lock:
            _cache[key] = hit
    return hit


def warm_up() -> None:
    """Синтезирует все звуки заранее (вызывать из фонового потока): первый звук без задержки."""
    for name, builders in SOUNDS.items():
        for i in range(len(builders)):
            get(name, i)
