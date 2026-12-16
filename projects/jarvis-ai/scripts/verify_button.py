r"""Verify a saved graphic button WITHOUT clicking it.

  .venv\Scripts\python.exe scripts\verify_button.py --label "Отключить" --window Happ --delay 5
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description="JarvisAI: verify saved graphic button without clicking")
    parser.add_argument("--label", required=True)
    parser.add_argument("--window", required=True)
    parser.add_argument("--delay", type=float, default=5.0)
    args = parser.parse_args()
    if sys.platform != "win32":
        print("Windows required.")
        return 3
    from jarvisai.ui_automation.windows import WindowsUIAutomation
    print(f"Bring {args.window!r} to foreground; keep cursor AWAY from the button for {args.delay:g} seconds...")
    time.sleep(max(0.0, min(float(args.delay), 15.0)))
    result = WindowsUIAutomation().verify_bound(args.label, args.window)
    if result.ok:
        print("OK: button found; no click performed.")
        print("Match confidence:", result.data.get("confidence", "n/a"))
        return 0
    print(f"Failed: {result.error_code}: {result.message}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
