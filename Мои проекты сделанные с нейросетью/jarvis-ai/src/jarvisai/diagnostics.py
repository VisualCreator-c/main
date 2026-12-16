"""Opt-in diagnostics. Log templates and argument values can contain private text."""
from collections import deque
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import platform
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from jarvisai import BUILD_DATE, RC, __version__, build_flags
from jarvisai.context_testing.hardware import HardwareDetector


class DiagnosticEvents(logging.Handler):
    def __init__(self):
        super().__init__()
        self.events = deque(maxlen=512)

    def emit(self, record):
        if not record.name.startswith("jarvisai."):
            return
        # Store a source location and type, never the message or traceback values.
        source = record.name.split(".")[1]
        if source not in {"agent", "voice", "chat", "core", "tools", "ui", "context_testing"}:
            source = "other"
        event = {"time": int(record.created), "component": source, "line": record.lineno,
                 "level": record.levelno}
        if record.exc_info and record.exc_info[0]:
            event["exception"] = record.exc_info[0].__name__[:64]
        self.events.append(event)

    def snapshot(self):
        self.acquire()
        try:
            return list(self.events)
        finally:
            self.release()


events = DiagnosticEvents()


def device_name(name):
    if not name:
        return None
    value = str(name)[:128]
    if any(marker in value for marker in ("JARVIS1.", "PRIVATE KEY", "/", "\\", "\n")):
        return "[скрыто]"
    return value


def write_report(desktop: Path, snapshot: dict, manager) -> Path:
    hw = HardwareDetector().detect()
    runtime = manager.compute_runtime()
    models = manager.diagnostic_models()
    report = dict(snapshot, version=__version__, rc=RC, build_date=BUILD_DATE,
                  channel=build_flags.BUILD_CHANNEL, os=platform.platform(), cpu=device_name(hw.cpu.name),
                  ram_total=hw.ram_total, ram_available=hw.ram_available,
                  gpu=[{"name": device_name(g.name), "vram": g.vram_total} for g in hw.gpus[:8]],
                  models=models, runtime=runtime.mode if runtime else None,
                  gpu_layers=runtime.offload if runtime else None,
                  actual_context=manager.confirm_active_context() if runtime else None)
    name = datetime.now().strftime("JarvisAI_Diagnostics_%Y%m%d_%H%M%S_") + uuid4().hex[:8]
    path = desktop / (name + ".zip")
    try:
        with ZipFile(path, "x", ZIP_DEFLATED) as archive:
            for filename, value in (("system.json", report), ("events.json", events.snapshot())):
                archive.writestr(filename, json.dumps(value, ensure_ascii=False, indent=2))
    except FileExistsError:
        raise
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path
