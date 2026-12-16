"""Реальные показатели ресурсов: CPU, RAM, GPU. Температуры нет по решению заказчика.

Недоступное значение — None (интерфейс показывает «Н/Д»), выдуманных значений нет.
Windows-специфичные части (NVML, PDH, WMI) импортируются лениво и защищены: сбой любой
из них не должен ронять приложение.
"""
from __future__ import annotations

import logging
import re
import sys
import threading
import time
from dataclasses import dataclass

import psutil

from jarvisai import winproc

log = logging.getLogger(__name__)
GIB = 1024 ** 3


@dataclass(frozen=True)
class ResourceSnapshot:
    cpu_percent: float | None
    ram_percent: float | None
    ram_used_gb: float | None
    ram_total_gb: float | None
    gpu_name: str | None
    gpu_percent: float | None


_ENGINE_RE = re.compile(r"luid_(0x[0-9a-fA-F]+_0x[0-9a-fA-F]+).*?engtype_([A-Za-z0-9]+)")


def aggregate_gpu_engines(values: dict[str, float]) -> float | None:
    """Загрузка GPU из счётчиков `GPU Engine(*)\\Utilization Percentage` (как в диспетчере
    задач): значения суммируются по (адаптер, тип движка), берётся самый загруженный."""
    groups: dict[tuple[str, str], float] = {}
    for name, val in values.items():
        m = _ENGINE_RE.search(name)
        if m is None:
            continue
        key = (m.group(1), m.group(2))
        groups[key] = groups.get(key, 0.0) + max(0.0, float(val))
    if not groups:
        return None
    return min(100.0, max(groups.values()))


class _GpuProbe:
    """Имя и загрузка GPU. Порядок: NVML (NVIDIA) → PDH (Windows) → только имя через CIM."""

    def __init__(self) -> None:
        self._nvml = None
        self._nvml_handle = None
        self._name: str | None = None
        self._name_lock = threading.Lock()
        self._pdh_query = None
        self._pdh_counters: dict[str, object] = {}
        self._pdh_failed = sys.platform != "win32"
        self._init_nvml()
        if self._name is None and sys.platform == "win32":
            threading.Thread(target=self._fetch_name_cim, daemon=True).start()

    def _init_nvml(self) -> None:
        try:
            import pynvml  # nvidia-ml-py
            pynvml.nvmlInit()
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            name = pynvml.nvmlDeviceGetName(handle)
            self._nvml, self._nvml_handle = pynvml, handle
            self._name = name.decode() if isinstance(name, bytes) else str(name)
        except Exception:
            self._nvml = None

    def _fetch_name_cim(self) -> None:
        """Имя видеокарты через PowerShell/CIM один раз при старте, в фоне."""
        try:
            done = winproc.run_powershell(None, "(Get-CimInstance Win32_VideoController).Name", timeout=10)
            out = done.stdout if done.ok else ""
            names = [n.strip() for n in out.splitlines() if n.strip()
                     and "Basic Render" not in n and "Basic Display" not in n]
            if names:
                with self._name_lock:
                    self._name = names[0]
        except Exception:
            log.debug("GPU name via CIM failed", exc_info=True)

    @property
    def name(self) -> str | None:
        with self._name_lock:
            return self._name

    def load(self) -> float | None:
        if self._nvml is not None:
            try:
                return float(self._nvml.nvmlDeviceGetUtilizationRates(self._nvml_handle).gpu)
            except Exception:
                return None
        return self._load_pdh()

    def _load_pdh(self) -> float | None:
        """Счётчики PDH. Названия счётчиков на не-английской Windows локализованы, поэтому
        здесь возможен «Н/Д» — это не проверено на реальной системе (см. PROJECT_STATUS)."""
        if self._pdh_failed:
            return None
        try:
            import win32pdh
            if self._pdh_query is None:
                self._pdh_query = win32pdh.OpenQuery()
                paths = win32pdh.ExpandCounterPath(r"\GPU Engine(*)\Utilization Percentage")
                self._pdh_counters = {p: win32pdh.AddCounter(self._pdh_query, p) for p in paths}
                win32pdh.CollectQueryData(self._pdh_query)
                return None  # первый замер — только база для разности
            win32pdh.CollectQueryData(self._pdh_query)
            values: dict[str, float] = {}
            for path, handle in self._pdh_counters.items():
                try:
                    _, v = win32pdh.GetFormattedCounterValue(handle, win32pdh.PDH_FMT_DOUBLE)
                    values[path] = v
                except Exception:
                    continue
            return aggregate_gpu_engines(values)
        except Exception:
            log.debug("PDH GPU counters unavailable", exc_info=True)
            self._pdh_failed = True
            return None


class ResourceMonitor:
    """Опрос ресурсов. `sample()` дешёвый (миллисекунды) и вызывается раз в секунду."""

    def __init__(self) -> None:
        psutil.cpu_percent(None)  # первый вызов — база
        self._gpu = _GpuProbe()

    def sample(self) -> ResourceSnapshot:
        try:
            cpu: float | None = psutil.cpu_percent(None)
        except Exception:
            cpu = None
        try:
            vm = psutil.virtual_memory()
            ram = (vm.percent, vm.used / GIB, vm.total / GIB)
        except Exception:
            ram = (None, None, None)
        return ResourceSnapshot(cpu, ram[0], ram[1], ram[2], self._gpu.name, self._gpu.load())


@dataclass(frozen=True)
class ProcessLoad:
    cpu: float | None = None
    gpu: float | None = None


class ChatProcessMonitor:
    """Sample only the llama-server process, including its Windows GPU engine counters."""
    def __init__(self) -> None:
        self._process = None
        self._query = None
        self._counters = {}
        self._retry_at = 0.0

    @staticmethod
    def _localized_gpu_paths(pdh) -> list[str]:
        english = r"\GPU Engine(*)\Utilization Percentage"
        try:
            found = pdh.ExpandCounterPath(english)
            if found:
                return found
        except Exception:
            pass
        import winreg
        key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Perflib\009"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as perflib:
            names = winreg.QueryValueEx(perflib, "Counter")[0]
        indices = dict(zip(names[1::2], names[::2]))
        engine, usage = (pdh.LookupPerfNameByIndex(None, int(indices[name]))
                         for name in ("GPU Engine", "Utilization Percentage"))
        return pdh.ExpandCounterPath(f"\\{engine}(*)\\{usage}")

    def _gpu_load(self, pid: int) -> float | None:
        if sys.platform != "win32":
            return None
        try:
            import win32pdh as pdh
            if self._query is None:
                now = time.monotonic()
                if now < self._retry_at:
                    return None
                self._retry_at = now + 8
                paths = [path for path in self._localized_gpu_paths(pdh) if f"(pid_{pid}_" in path.casefold()]
                if not paths:
                    return None
                self._query = pdh.OpenQuery()
                self._counters = {path: pdh.AddCounter(self._query, path) for path in paths}
                pdh.CollectQueryData(self._query)
                return None
            pdh.CollectQueryData(self._query)
            values = {}
            for path, handle in self._counters.items():
                try:
                    _, values[path] = pdh.GetFormattedCounterValue(handle, pdh.PDH_FMT_DOUBLE)
                except Exception:
                    continue
            load = aggregate_gpu_engines(values)
            if load is None:
                self._close_query()
            return load
        except Exception:
            self._close_query()
            log.debug("Chat GPU counters unavailable", exc_info=True)
            return None

    def sample(self, pid: int | None, *, gpu_enabled: bool) -> ProcessLoad:
        if pid is None:
            self.close()
            return ProcessLoad()
        try:
            fresh = self._process is None or self._process.pid != pid
            if fresh:
                self.close()
                self._process = psutil.Process(pid)
            cpu = self._process.cpu_percent(None) / (psutil.cpu_count() or 1)
        except (psutil.Error, OSError):
            self.close()
            return ProcessLoad()
        gpu = self._gpu_load(pid) if gpu_enabled else 0.0
        return ProcessLoad(None if fresh else min(100.0, cpu), gpu)

    def _close_query(self) -> None:
        if self._query is not None:
            try:
                import win32pdh
                win32pdh.CloseQuery(self._query)
            except Exception:
                log.debug("Could not close chat GPU counters", exc_info=True)
            finally:
                self._query = None
                self._counters = {}

    def close(self) -> None:
        self._close_query()
        self._process = None
        self._retry_at = 0.0


def format_percent(v: float | None, na: str) -> str:
    return na if v is None else f"{v:.0f}%"


def format_ram(used: float | None, total: float | None, na: str) -> str:
    return na if used is None or total is None else f"{used:.1f} / {total:.0f} GB"
