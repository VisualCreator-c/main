"""Read-only foreground/window diagnostic. Add --focus to explicitly request a switch."""
from __future__ import annotations
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare foreground HWND with a JarvisAI target")
    parser.add_argument("--window", default="клаудфлэр")
    parser.add_argument("--focus", action="store_true", help="Request focusing the named window")
    args = parser.parse_args()
    if sys.platform != "win32":
        print("This diagnostic requires Windows.")
        return 2

    from jarvisai.winctl.api import Win32WindowApi
    from jarvisai.winctl.manager import WindowManager
    from jarvisai.winctl.matching import match_windows
    api = Win32WindowApi()
    manager = WindowManager(api)

    def snapshot(title: str) -> None:
        foreground = int(api.u32.GetForegroundWindow() or 0)
        active = api.get_info(foreground) if foreground else None
        chosen = match_windows(api.enum_windows(), manager.build_target(args.window))
        print(f"{title}: foreground HWND={foreground:#x}")
        if active:
            print(f"  active: title={active.title!r} pid={active.pid} process={active.process!r}")
        print(f"  target match: {chosen.status} / {chosen.reason}")
        if chosen.window:
            selected = api.get_info(chosen.window.hwnd)
            print(f"  selected: title={chosen.window.title!r} hwnd={chosen.window.hwnd:#x} "
                  f"pid={chosen.window.pid} process={chosen.window.process!r} "
                  f"foreground={selected.foreground if selected else None}")
        else:
            print(f"  candidate count={len(chosen.candidates)}")

    snapshot("Before")
    if args.focus:
        print("  requested focus:", manager.act("focus", args.window))
        snapshot("After")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
