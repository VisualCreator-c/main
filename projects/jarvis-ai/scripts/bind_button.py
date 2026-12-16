r"""Bind a graphic button (no accessible name) to an action name.

  .venv\Scripts\python.exe scripts\bind_button.py --label "Отключить" --window Happ [--expect DISCONNECTED]

Within the countdown hover the mouse pointer over the button. Only the picture
hash and the relative position are stored (never the screenshot).
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description="JarvisAI: bind a graphic button")
    parser.add_argument("--label", required=True)
    parser.add_argument("--window", required=True)
    parser.add_argument("--expect", default="", help="text that must appear after the click")
    parser.add_argument("--delay", type=float, default=6.0)
    args = parser.parse_args()
    if sys.platform != "win32":
        print("Windows required.")
        return 3
    from jarvisai.ui_automation.windows import WindowsUIAutomation
    print(f"Bring the {args.window!r} window to the foreground and hover the button within {args.delay:g} s...")
    for left in range(int(args.delay), 0, -1):
        print(left, end=" ", flush=True)
        time.sleep(1)
    result = WindowsUIAutomation().bind_button(args.label, args.window, args.expect, delay=0.0)
    print()
    print("OK: button bound." if result.ok else f"Failed: {result.error_code}: {result.message}")
    return 0 if result.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
