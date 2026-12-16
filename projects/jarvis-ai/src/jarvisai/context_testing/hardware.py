"""Hardware detection on the machine JarvisAI is running on. Every OS boundary is injectable.

Anything that cannot be detected is ``None`` / absent and listed in ``problems``; nothing is invented.
Windows-specific probes (registry, PDH, kernel32) were not exercised on real Windows hardware in the
development environment; unit tests use mocks.
"""
from __future__ import annotations

import logging
import os
import platform
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)
MIB = 1024 ** 2


@dataclass(frozen=True)
class GpuInfo:
    name: str | None
    vendor: str                      # nvidia | amd | intel | other | unknown
    vram_total: int | None
    vram_free: int | None
    source: str                      # nvml | nvidia-smi | registry | cim
    note: str = ""


@dataclass(frozen=True)
class CpuInfo:
    name: str | None = None
    physical_cores: int | None = None
    logical_cores: int | None = None
    features: tuple[str, ...] = ()
    features_known: bool = False


@dataclass(frozen=True)
class HardwareInfo:
    ram_total: int | None
    ram_available: int | None
    gpus: tuple[GpuInfo, ...] = ()
    cpu: CpuInfo = field(default_factory=CpuInfo)
    gpu_backends: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()
    platform: str = ""

    @property
    def primary_gpu(self) -> GpuInfo | None:
        if not self.gpus:
            return None
        return max(self.gpus, key=lambda g: (g.vram_total or -1))

    def with_memory(self, total: int | None, available: int | None) -> "HardwareInfo":
        return replace(self, ram_total=total, ram_available=available)


def vendor_of(name: str | None) -> str:
    low = (name or "").lower()
    if any(k in low for k in ("nvidia", "geforce", "quadro", "rtx", "gtx", "tesla")):
        return "nvidia"
    if any(k in low for k in ("amd", "radeon", "ati ")):
        return "amd"
    if any(k in low for k in ("intel", "iris", "uhd graphics", "arc ")):
        return "intel"
    return "other" if low else "unknown"


def _decode(value) -> str:
    return value.decode(errors="replace") if isinstance(value, bytes) else str(value)


# ---------------------------------------------------------------------------------- default boundaries
def _default_nvml():
    import pynvml  # nvidia-ml-py, optional
    return pynvml


def _default_run(cmd: list[str], timeout: float = 10.0) -> str:
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    kwargs = {"creationflags": flags} if flags else {}
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=True, **kwargs).stdout


def _default_registry_reader() -> list[dict]:
    import winreg
    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    out: list[dict] = []

    def value(key, name):
        try:
            return winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as root:
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            if not sub.isdigit():
                continue
            try:
                with winreg.OpenKey(root, sub) as key:
                    desc = value(key, "DriverDesc")
                    mem = value(key, "HardwareInformation.qwMemorySize")
                    if mem is None:
                        mem = value(key, "HardwareInformation.MemorySize")
                    if isinstance(mem, (bytes, bytearray)):
                        mem = int.from_bytes(mem, "little")
                    if desc:
                        out.append({"name": _decode(desc), "vram_total": int(mem) if mem else None})
            except OSError:
                continue
    return out


def _default_pdh_dedicated_usage() -> int | None:
    import win32pdh  # pywin32, optional
    query = win32pdh.OpenQuery()
    try:
        paths = win32pdh.ExpandCounterPath(r"\GPU Adapter Memory(*)\Dedicated Usage")
        handles = [win32pdh.AddCounter(query, p) for p in paths]
        win32pdh.CollectQueryData(query)
        values = []
        for h in handles:
            try:
                values.append(int(win32pdh.GetFormattedCounterValue(h, win32pdh.PDH_FMT_LARGE)[1]))
            except Exception:
                continue
        return max(values) if values else None
    finally:
        win32pdh.CloseQuery(query)


def _default_cpu_name() -> str | None:
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or None


def _default_cpu_features() -> tuple[tuple[str, ...], bool]:
    if sys.platform == "win32":
        try:
            import ctypes
            probe = ctypes.windll.kernel32.IsProcessorFeaturePresent
            found = [n for n, code in (("avx", 39), ("avx2", 40), ("avx512f", 41)) if probe(code)]
            return tuple(found), True
        except Exception:
            return (), False
    try:
        text = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
        flags = next((ln.split(":", 1)[1].split() for ln in text.splitlines() if ln.startswith("flags")), [])
        return tuple(f for f in ("avx", "avx2", "avx512f", "fma", "f16c") if f in flags), True
    except OSError:
        return (), False


class HardwareDetector:
    def __init__(self, *, platform_name: str | None = None, psutil_module=None, nvml_factory: Callable | None = None,
                 run_command: Callable | None = None, registry_reader: Callable | None = None,
                 pdh_reader: Callable | None = None, file_exists: Callable[[str], bool] | None = None,
                 cpu_name_reader: Callable | None = None, cpu_features_reader: Callable | None = None,
                 system_dir: str | None = None) -> None:
        self._platform = platform_name or sys.platform
        self._psutil = psutil_module
        self._nvml_factory = nvml_factory or _default_nvml
        self._run = run_command or _default_run
        self._registry = registry_reader or _default_registry_reader
        self._pdh = pdh_reader or _default_pdh_dedicated_usage
        self._exists = file_exists or os.path.exists
        self._cpu_name = cpu_name_reader or _default_cpu_name
        self._cpu_features = cpu_features_reader or _default_cpu_features
        self._system_dir = system_dir if system_dir is not None else os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"), "System32")

    def _ps(self):
        if self._psutil is None:
            import psutil
            self._psutil = psutil
        return self._psutil

    # ---- memory
    def memory(self) -> tuple[int | None, int | None, str | None]:
        """(total, available, problem). Cheap: used on every model (re)start."""
        try:
            vm = self._ps().virtual_memory()
            return int(vm.total), int(vm.available), None
        except Exception as exc:
            return None, None, f"ram_unavailable: {type(exc).__name__}"

    # ---- GPU probes
    def _nvml_gpus(self) -> list[GpuInfo]:
        nvml = self._nvml_factory()
        nvml.nvmlInit()
        try:
            gpus = []
            for i in range(int(nvml.nvmlDeviceGetCount())):
                h = nvml.nvmlDeviceGetHandleByIndex(i)
                mem = nvml.nvmlDeviceGetMemoryInfo(h)
                gpus.append(GpuInfo(_decode(nvml.nvmlDeviceGetName(h)), "nvidia", int(mem.total), int(mem.free), "nvml"))
            return gpus
        finally:
            try:
                nvml.nvmlShutdown()
            except Exception:
                pass

    def _smi_gpus(self) -> list[GpuInfo]:
        out = self._run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"])
        gpus = []
        for line in out.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 3:
                continue
            try:
                gpus.append(GpuInfo(parts[0], "nvidia", int(float(parts[1])) * MIB, int(float(parts[2])) * MIB,
                                    "nvidia-smi"))
            except ValueError:
                gpus.append(GpuInfo(parts[0], "nvidia", None, None, "nvidia-smi"))
        return gpus

    def _other_gpus(self, have_nvidia: bool, problems: list[str]) -> list[GpuInfo]:
        gpus: list[GpuInfo] = []
        try:
            for row in self._registry():
                name = row.get("name")
                low = (name or "").lower()
                if "basic render" in low or "basic display" in low or "remote display" in low:
                    continue
                vendor = vendor_of(name)
                if vendor == "nvidia" and have_nvidia:
                    continue
                note = "integrated or shared memory: dedicated VRAM not reported" if not row.get("vram_total") else ""
                gpus.append(GpuInfo(name, vendor, row.get("vram_total") or None, None, "registry", note))
        except Exception as exc:
            problems.append(f"gpu_registry_unavailable: {type(exc).__name__}")
        if not gpus:
            try:
                for line in self._run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                       "(Get-CimInstance Win32_VideoController).Name"]).splitlines():
                    name = line.strip()
                    if name and "basic" not in name.lower() and not (vendor_of(name) == "nvidia" and have_nvidia):
                        gpus.append(GpuInfo(name, vendor_of(name), None, None, "cim", "VRAM not reported"))
            except Exception as exc:
                problems.append(f"gpu_cim_unavailable: {type(exc).__name__}")
        known = [g for g in gpus if g.vram_total]
        if len(gpus) == 1 and len(known) == 1:       # free VRAM only when the adapter is unambiguous
            try:
                used = self._pdh()
                if used is not None:
                    gpus[0] = replace(gpus[0], vram_free=max(0, gpus[0].vram_total - int(used)))
            except Exception:
                problems.append("vram_free_unavailable")
        return gpus

    def _backends(self, nvidia_ok: bool) -> tuple[str, ...]:
        found = []
        if nvidia_ok:
            found.append("nvidia-driver")
        if self._platform == "win32":
            for dll, label in (("nvcuda.dll", "cuda-driver"), ("vulkan-1.dll", "vulkan-loader")):
                try:
                    if self._exists(os.path.join(self._system_dir, dll)):
                        found.append(label)
                except Exception:
                    pass
        return tuple(found)

    def detect(self) -> HardwareInfo:
        problems: list[str] = []
        total, avail, problem = self.memory()
        if problem:
            problems.append(problem)
        gpus: list[GpuInfo] = []
        try:
            gpus = self._nvml_gpus()
        except Exception:
            try:
                gpus = self._smi_gpus()
            except Exception:
                gpus = []
        nvidia_ok = bool(gpus)
        if self._platform == "win32":
            gpus += self._other_gpus(nvidia_ok, problems)
        if not gpus:
            problems.append("no_gpu_detected_or_telemetry_unavailable")
        try:
            ps = self._ps()
            phys, logical = ps.cpu_count(logical=False), ps.cpu_count(logical=True)
        except Exception:
            phys = logical = None
            problems.append("cpu_count_unavailable")
        try:
            name = self._cpu_name()
        except Exception:
            name = None
        try:
            feats, known = self._cpu_features()
        except Exception:
            feats, known = (), False
        return HardwareInfo(total, avail, tuple(gpus), CpuInfo(name, phys, logical, tuple(feats), known),
                            self._backends(nvidia_ok), tuple(problems), self._platform)
