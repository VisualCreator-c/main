"""Catalogue estimates before download. The GGUF planner refines these after installation."""
from dataclasses import dataclass
from pathlib import Path
import shutil
from jarvisai.context_testing.hardware import HardwareDetector, HardwareInfo

GIB = 1 << 30
SMALL_PC = 8 * GIB
MEDIUM_PC = 16 * GIB
MEDIUM_GPU = 6 * GIB
OS_RESERVE = 1 * GIB             # Conservative lower bound for OS + a minimum KV allocation.


@dataclass(frozen=True)
class MachineProfile:
    hardware: HardwareInfo
    disk_free: int | None

    @classmethod
    def detect(cls, folder: Path):
        volume = next((p for p in (folder, *folder.parents) if p.is_dir()), None)
        try:
            disk = shutil.disk_usage(volume).free if volume else None
        except OSError:
            disk = None
        return cls(HardwareDetector().detect(), disk)


def suitability(profile, model_id, size, *, installed=False):
    hw = profile.hardware
    ram = hw.ram_total
    gpu = hw.primary_gpu
    vram = gpu.vram_total if gpu else 0
    if not installed and profile.disk_free is not None and size > profile.disk_free:
        return "impossible"
    if ram and vram is not None and size + OS_RESERVE > ram + vram:
        return "impossible"
    if hw.ram_available and size + OS_RESERVE > hw.ram_available + (vram or 0):
        return "discouraged"
    if model_id in ("jarvis-nano", "jarvis-lite"):
        return "recommended" if ram else "slow"
    if not ram or ram <= SMALL_PC or not vram:
        return "discouraged"
    if ram >= MEDIUM_PC and vram >= MEDIUM_GPU:
        return "slow" if model_id == "jarvis-ultra" and vram < 8 * GIB else "recommended"
    return "slow"
