"""Воспроизведение звуков интерфейса.

* Поток вывода открывается ПО ТРЕБОВАНИЮ и закрывается после 3 с тишины — приложение не держит
  аудиоустройство открытым (иначе у Bluetooth-гарнитур не засыпает звук, а процессор тикает зря).
* После ошибки устройство можно открыть заново с короткой паузой между попытками.
* Одинаковые звуки ограничены по частоте (дребезг мыши не превращается в пулемёт).
* У события несколько вариантов звука: выбираются случайно, но не повторяют предыдущий.
* Общая громкость (`set_master`) действует на всё, что играет прямо сейчас (см. mixer.py).
"""
from __future__ import annotations

import logging
import random
import time
from typing import Callable, Protocol

from jarvisai.audio import synth
from jarvisai.audio.mixer import Mixer

log = logging.getLogger(__name__)
IDLE_CLOSE_SECONDS = 3.0
BACKEND_RETRY_SECONDS = 2.0
MIN_GAP = {"hover": 0.12, "click": 0.04, "volume_tick": 0.07}
DEFAULT_GAP = 0.06


class AudioBackend(Protocol):
    def start(self, render: Callable[[int], object]) -> None: ...
    def stop(self) -> None: ...


class NullBackend:
    """Ничего не воспроизводит (тесты, снимки экрана, отсутствие звука)."""

    def start(self, render) -> None:
        pass

    def stop(self) -> None:
        pass


class SoundDeviceBackend:
    def __init__(self, device: str | None = None) -> None:
        self._stream = None
        self._device = device            # имя устройства вывода из настроек; None — по умолчанию

    def set_device(self, name: str | None) -> bool:
        if name == self._device:
            return False
        self._device = name
        self.stop()                  # поток переоткроется на новом устройстве при следующем звуке
        return True

    def _resolve(self):
        """Имя → индекс sounddevice; неизвестное устройство → None (по умолчанию), без ошибок."""
        if not self._device:
            return None
        try:
            from jarvisai.voice.audio_in import list_devices, resolve_device
            dev = resolve_device(self._device, list_devices("output"))
            return dev.index if dev else None
        except Exception:
            log.debug("output device lookup failed", exc_info=True)
            return None

    def start(self, render) -> None:
        if self._stream is not None:
            if self._stream.active:
                return
            self.stop()
        import sounddevice as sd

        def callback(outdata, frames, time_info, status) -> None:
            outdata[:] = render(frames)

        stream = sd.OutputStream(samplerate=synth.SAMPLE_RATE, channels=2, dtype="float32",
                                 latency="low", callback=callback, device=self._resolve())
        self._stream = stream
        try:
            stream.start()
        except Exception:
            self.stop()
            raise

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                try:
                    stream.stop()
                finally:
                    stream.close()
            except Exception:
                log.debug("audio stream close failed", exc_info=True)


class SoundManager:
    def __init__(self, backend: AudioBackend | None = None, enabled: bool = True, volume: float = 0.5,
                 hover: bool = False, clock: Callable[[], float] = time.monotonic,
                 master: float = 1.0, rng: random.Random | None = None) -> None:
        self._backend = backend or NullBackend()
        self._enabled, self._volume, self._hover = enabled, volume, hover
        self._clock = clock
        self._rng = rng or random.Random()
        self._mixer = Mixer()
        self._last: dict[str, float] = {}
        self._last_variant: dict[str, int] = {}
        self._started = False
        self._idle_since: float | None = None
        self._retry_after = float("-inf")
        self._master = 1.0
        self.set_master(master)

    def configure(self, enabled: bool, volume: float, hover: bool) -> None:
        self._enabled, self._volume, self._hover = enabled, max(0.0, min(1.0, volume)), hover
        if not enabled or self._volume == 0:
            self.interrupt()
        self._update_gain()

    def set_output_device(self, name: str | None) -> None:
        """Устройство вывода звуков интерфейса (настройка голоса «Устройство вывода»); None — по умолчанию."""
        setter = getattr(self._backend, "set_device", None)
        if setter is not None and setter(name):
            self._mixer.clear()
            self._started = False
            self._idle_since = None
            self._retry_after = float("-inf")
            self._update_gain()

    def set_master(self, volume: float) -> None:
        """Общая громкость приложения 0..1 (нижний ползунок). Влияет и на уже играющие звуки."""
        self._master = max(0.0, min(1.0, float(volume)))
        if self._master == 0:
            self.interrupt()
        self._update_gain()

    def _update_gain(self) -> None:
        self._mixer.set_master(self.master_gain * self.gain, immediate=not self._started)

    def interrupt(self) -> None:
        self._mixer.fade_out()

    def stop_preview(self) -> None:
        self._mixer.fade_out("preview")

    @property
    def master(self) -> float:
        return self._master

    @property
    def master_gain(self) -> float:
        return self._master ** 1.6

    @property
    def gain(self) -> float:
        return self._volume ** 1.6          # громкость на слух нелинейна

    def _pick_variant(self, name: str) -> int:
        n = synth.variant_count(name)
        if n <= 1:
            return 0
        last = self._last_variant.get(name, -1)
        choices = [i for i in range(n) if i != last]
        return self._rng.choice(choices)

    def play(self, name: str, gain: float = 1.0, pan: float = 0.0, variant: int | None = None, *, preview: bool = False) -> bool:
        """True, если звук поставлен на воспроизведение. pan: -1 слева … +1 справа;
        variant — номер варианта (иначе выбирается сам, без повтора предыдущего)."""
        if not self._enabled or self._volume <= 0.0 or self._master <= 0.0:
            return False
        if name == "hover" and not (self._hover or preview):
            return False
        if name not in synth.SOUNDS:
            return False
        now = self._clock()
        if now < self._retry_after:
            return False
        elapsed = now - self._last.get(name, float("-inf"))
        if not preview and elapsed < MIN_GAP.get(name, DEFAULT_GAP):
            return False
        if variant is None:
            variant = self._pick_variant(name)
            gain *= 1.0 + self._rng.uniform(-0.06, 0.06)     # лёгкий «живой» разброс громкости
        variant %= synth.variant_count(name)
        group = "preview" if preview else "timer" if name == "timer_done" else "interface"
        if preview:
            self._mixer.fade_out("interface")
        self._mixer.play(synth.get(name, variant), gain, pan, group=group)
        try:
            self._backend.start(self._mixer.render)
            self._started = True
            self._idle_since = None
        except Exception:
            log.warning("не удалось открыть устройство вывода звука", exc_info=True)
            self._retry_after = now + BACKEND_RETRY_SECONDS
            self._started = False
            self._mixer.clear()
            self._update_gain()
            return False
        if not preview:
            self._last[name] = now
        self._last_variant[name] = variant
        return True

    def idle_check(self) -> None:
        """Вызывать раз в секунду: закрывает поток после тишины."""
        if not self._started:
            return
        if self._mixer.active():
            self._idle_since = None
            return
        now = self._clock()
        if self._idle_since is None:
            self._idle_since = now
        elif now - self._idle_since >= IDLE_CLOSE_SECONDS:
            self._backend.stop()
            self._started = False
            self._idle_since = None

    def shutdown(self) -> None:
        self._mixer.clear()
        self._backend.stop()
        self._started = False
