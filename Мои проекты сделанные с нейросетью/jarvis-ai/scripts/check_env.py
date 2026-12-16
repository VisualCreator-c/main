"""Диагностика окружения: что установлено, что нет. Запуск: python scripts/check_env.py"""
from __future__ import annotations

import importlib
import platform
import sys

# (модуль, нужен на Windows, комментарий)
MODULES = [
    ("PySide6", True, "GUI"),
    ("numpy", True, "аудио и инференс"),
    ("psutil", True, "CPU/RAM"),
    ("sounddevice", True, "микрофон/динамики"),
    ("vosk", True, "распознавание речи"),
    ("rapidfuzz", True, "нечёткий поиск"),
    ("send2trash", True, "корзина"),
    ("mss", True, "скриншоты"),
    ("win32api", True, "pywin32"),
    ("comtypes", True, "COM для Windows UI Automation"),
    ("pycaw", True, "громкость"),
    ("uiautomation", True, "UI Automation"),
    ("pynvml", False, "GPU NVIDIA (необязательно)"),
]


def main() -> int:
    print(f"Python {platform.python_version()} · {platform.system()} {platform.release()} · {platform.machine()}")
    if sys.version_info < (3, 11):
        print("! Нужен Python 3.11+")
    is_win = sys.platform == "win32"
    missing_required = 0
    for name, required, note in MODULES:
        detail = ""
        try:
            importlib.import_module(name)
            status = "OK"
        except ImportError:
            status = "нет"
        except Exception as exc:  # например sounddevice: OSError, если нет PortAudio
            status = "СБОЙ"
            detail = f" ({type(exc).__name__}: {exc})"
        if status != "OK" and required and is_win:
            missing_required += 1
        print(f"  {name:<14} {status:<5} {note}{detail}")
    if is_win and missing_required:
        print(r"Установи/обнови зависимости: .venv\Scripts\python.exe -m pip install -r requirements.txt")
    if not is_win:
        print("Не Windows: модули управления ПК недоступны, работают только платформо-независимые тесты.")
    return 1 if missing_required else 0


if __name__ == "__main__":
    raise SystemExit(main())
