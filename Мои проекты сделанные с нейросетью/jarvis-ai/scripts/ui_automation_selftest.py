r"""Проверка Windows UI Automation для текущего активного окна.

Запуск из корня проекта:
  .venv\Scripts\python.exe scripts\ui_automation_selftest.py
  .venv\Scripts\python.exe scripts\ui_automation_selftest.py --window Discord
"""
from __future__ import annotations

import argparse
import importlib.metadata
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Диагностика Windows UI Automation")
    parser.add_argument("--window", default="", help="часть заголовка окна, например Discord")
    args = parser.parse_args()

    print(f"Python: {sys.version.split()[0]} · platform={sys.platform}")
    if sys.platform != "win32":
        print("ОШИБКА: UI Automation работает только в Windows.")
        return 2

    try:
        import uiautomation as auto
        try:
            version = importlib.metadata.version("uiautomation")
        except importlib.metadata.PackageNotFoundError:
            version = getattr(auto, "VERSION", "unknown")
        print(f"uiautomation: {version}")
        print("thread initializer:", "available" if callable(
            getattr(auto, "UIAutomationInitializerInThread", None)) else "fallback API")
    except Exception as exc:
        print(f"ОШИБКА импорта uiautomation: {type(exc).__name__}: {exc}")
        print(r"Установи зависимости: .venv\Scripts\python.exe -m pip install -r requirements.txt")
        return 3

    from jarvisai.ui_automation.windows import WindowsUIAutomation
    result = WindowsUIAutomation().inspect(args.window)
    if not result.ok:
        print(f"UIA: FAILED · {result.error_code}: {result.message}")
        return 4

    window = result.data.get("window", "<без заголовка>")
    elements = result.data.get("elements", [])
    print(f"UIA: OK · window={window!r} · controls={len(elements)}")
    for item in elements[:40]:
        state = "enabled" if item.get("enabled", True) else "disabled"
        print(f"  [{item.get('type', '?')}] {item.get('name', '')} · {state}")
    warnings = result.data.get("tree_warnings", [])
    for warning in warnings:
        print("WARNING:", warning)
    if not elements:
        print("В этом окне нет доступных UIA-контролов; попробуй другое приложение или запусти Jarvis и цель с одинаковым уровнем прав.")
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
