"""Захват звука с микрофона (sounddevice): список устройств, поток 16 кГц mono, ресемплинг,
классификация ошибок, наблюдение за «потерей» микрофона.

Колбэк PortAudio только кладёт блоки в очередь (никакой тяжёлой работы в аудиопотоке).
"""
from __future__ import annotations

import logging
import queue
import time
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from jarvisai.voice.vad import FRAME, SAMPLE_RATE

log = logging.getLogger(__name__)
LOST_AFTER_SECONDS = 2.0       # столько секунд без блоков при открытом потоке = микрофон потерян


@dataclass(frozen=True)
class DeviceInfo:
    index: int
    name: str
    default: bool = False


class MicError(Exception):
    """Ошибка микрофона с кодом для интерфейса: mic_not_found | mic_busy | mic_denied | mic_error."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


def classify_error(exc: BaseException) -> MicError:
    """Эвристика по тексту ошибки PortAudio/Windows (на настоящей системе тексты могут отличаться)."""
    text = f"{type(exc).__name__}: {exc}"
    low = text.lower()
    if any(k in low for k in ("access is denied", "permission", "доступ запрещ", "privacy", "unanticipated host")):
        return MicError("mic_denied", text)      # «Unanticipated host error» — типичный след запрета доступа к микрофону
    if any(k in low for k in ("invalid device", "no default input", "device unavailable", "no input device",
                              "error querying device", "-9996", "-9997")):
        return MicError("mic_not_found", text)
    if any(k in low for k in ("device busy", "in use", "exclusive", "-9985")):
        return MicError("mic_busy", text)
    return MicError("mic_error", text)


class MicSource(Protocol):
    def open(self) -> None: ...
    def read(self, timeout: float) -> np.ndarray | None: ...
    def close(self) -> None: ...
    @property
    def lost(self) -> bool: ...


def _sd() -> Any:
    try:
        import sounddevice as sd  # импорт по требованию: без PortAudio модуль всё равно импортируется
    except (ImportError, OSError) as exc:      # нет пакета или библиотеки PortAudio
        raise MicError("mic_error", f"audio backend unavailable: {exc}") from exc
    return sd


def list_devices(kind: str = "input", sd: Any = None) -> list[DeviceInfo]:
    """Устройства ввода/вывода без дублей по имени (на Windows одно устройство видно через несколько API)."""
    sd = sd or _sd()
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    try:
        devices = list(sd.query_devices())
        default_idx = sd.default.device[0 if kind == "input" else 1]
    except Exception as exc:
        raise classify_error(exc) from exc
    seen: set[str] = set()
    out: list[DeviceInfo] = []
    for i, d in enumerate(devices):
        if int(d.get(key, 0)) <= 0:
            continue
        name = str(d["name"]).strip()
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        out.append(DeviceInfo(i, name, i == default_idx))
    return out


def resolve_device(name: str | None, devices: list[DeviceInfo]) -> DeviceInfo | None:
    """Имя из настроек → устройство. MME обрезает имена до 31 символа, поэтому допускаем префикс."""
    if not name:
        return None
    low = name.strip().lower()
    for d in devices:
        if d.name.lower() == low:
            return d
    for d in devices:
        n = d.name.lower()
        if n.startswith(low) or low.startswith(n):
            return d
    return None


class Resampler:
    """Простой ресемплер для устройств, не умеющих 16 кГц: сглаживание + линейная интерполяция.
    Для распознавания речи этого достаточно; не предназначен для музыки."""

    def __init__(self, src_rate: int, dst_rate: int = SAMPLE_RATE) -> None:
        self.src, self.dst = src_rate, dst_rate
        self._pos = 0.0
        self._tail = np.zeros(1, np.float32)

    def process(self, x: np.ndarray) -> np.ndarray:
        x = x.astype(np.float32)
        if self.src == self.dst:
            return x
        ratio = self.src / self.dst
        if ratio > 1.0:                                      # понижение: скользящее среднее как ФНЧ
            k = int(round(ratio))
            if k > 1:
                x = np.convolve(x, np.ones(k, np.float32) / k, mode="same")
        buf = np.concatenate([self._tail, x])
        n_out = int(max(0, np.floor((len(buf) - 1 - self._pos) / ratio) + 1))
        pos = self._pos + np.arange(n_out) * ratio
        i0 = np.floor(pos).astype(np.int64)
        frac = (pos - i0).astype(np.float32)
        i1 = np.minimum(i0 + 1, len(buf) - 1)
        out = buf[i0] * (1.0 - frac) + buf[i1] * frac
        consumed = (self._pos + n_out * ratio)
        keep_from = int(np.floor(consumed))
        self._tail = buf[keep_from:]
        self._pos = consumed - keep_from
        return out


class MicCapture:
    """Поток ввода. Выдаёт блоки int16 по FRAME отсчётов 16 кГц mono через `read`."""

    def __init__(self, device_name: str | None = None, sd: Any = None, clock=time.monotonic) -> None:
        self._name = device_name
        self._sd = sd
        self._clock = clock
        self._q: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)
        self._stream: Any = None
        self._resampler: Resampler | None = None
        self._pending = np.zeros(0, np.float32)
        self._last_block = 0.0
        self.status_events = 0              # PortAudio status flags seen (input overflow etc.)
        self.dropped_blocks = 0             # blocks discarded because the consumer was too slow
        self.blocks_in = 0
        self.rate = SAMPLE_RATE             # actual stream rate (16000 unless the device needed resampling)
        self.device: DeviceInfo | None = None

    @property
    def lost(self) -> bool:
        return self._stream is not None and (self._clock() - self._last_block) > LOST_AFTER_SECONDS

    def open(self) -> None:
        sd = self._sd or _sd()
        self._sd = sd
        devices = list_devices("input", sd)
        if not devices:
            raise MicError("mic_not_found", "no input devices")
        dev = resolve_device(self._name, devices)
        if self._name and dev is None:
            raise MicError("mic_not_found", f"device not found: {self._name}")
        if dev is None:
            dev = next((d for d in devices if d.default), devices[0])
        self.device = dev
        last: BaseException | None = None
        for rate in (SAMPLE_RATE, None):                     # сначала 16 кГц, затем родная частота + ресемплинг
            try:
                self._start_stream(dev, rate)
                return
            except Exception as exc:                          # noqa: BLE001 — классифицируем ниже
                last = exc
                self._stream = None
        raise classify_error(last) if last else MicError("mic_error", "unknown")

    def _start_stream(self, dev: DeviceInfo, rate: int | None) -> None:
        sd = self._sd
        if rate is None:
            rate = int(sd.query_devices(dev.index)["default_samplerate"])
        self._resampler = None if rate == SAMPLE_RATE else Resampler(rate)
        block = int(FRAME * rate / SAMPLE_RATE)
        self._pending = np.zeros(0, np.float32)

        def callback(indata, frames, time_info, status) -> None:
            self.blocks_in += 1
            if status:
                self.status_events += 1
                if self.status_events <= 3 or self.status_events % 100 == 0:
                    log.warning("audio input status: %s (event #%d)", status, self.status_events)
            x = np.asarray(indata, dtype=np.float32)
            x = x[:, 0] if x.ndim == 2 else x
            if self._resampler is not None:
                x = self._resampler.process(x)
            self._pending = np.concatenate([self._pending, x])
            while len(self._pending) >= FRAME:
                chunk, self._pending = self._pending[:FRAME], self._pending[FRAME:]
                pcm = np.clip(chunk * 32768.0, -32768, 32767).astype(np.int16)
                try:
                    self._q.put_nowait(pcm)
                except queue.Full:                           # потребитель отстал: теряем старое
                    self.dropped_blocks += 1
                    try:
                        self._q.get_nowait()
                    except queue.Empty:
                        pass
                    self._q.put_nowait(pcm)
            self._last_block = self._clock()

        stream = sd.InputStream(samplerate=rate, channels=1, dtype="float32", blocksize=block,
                                device=dev.index, callback=callback)
        stream.start()
        self._stream = stream
        self.rate = rate
        self._last_block = self._clock()
        log.info("microphone opened: [%d] %s, %d Hz%s", dev.index, dev.name, rate,
                 "" if rate == SAMPLE_RATE else " (resampled to 16000)")

    def read(self, timeout: float = 0.1) -> np.ndarray | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def discard_pending(self) -> None:
        """Drop audio already queued at a speech playback boundary."""
        for _ in range(self._q.qsize()):
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                log.debug("input stream close failed", exc_info=True)
        self.discard_pending()
