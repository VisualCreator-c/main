r"""Offline check of Tesseract OCR for Jarvis custom-window conditions.

Examples:
  .venv\Scripts\python.exe scripts\ocr_selftest.py
  .venv\Scripts\python.exe scripts\ocr_selftest.py --window Happ --text CONNECTED
No screenshots are written or logged by this script.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))


def main() -> int:
    parser = argparse.ArgumentParser(description='JarvisAI local OCR diagnostics')
    parser.add_argument('--window', default='', help='part of an open window title')
    parser.add_argument('--text', default='', help='text to check in the window')
    parser.add_argument('--focus-delay', type=float, default=4.0,
                        help='seconds to bring the target window to foreground')
    args = parser.parse_args()

    from jarvisai.vision.visible_text import ocr_status
    info = ocr_status()
    if not info['available']:
        print('OCR unavailable:', info['reason'])
        print(r'Windows: powershell -ExecutionPolicy Bypass -File scripts\setup_ocr_windows.ps1')
        return 2
    print('OCR available:', info['engine'])
    print('Languages:', ', '.join(info['languages']))
    if not args.window and not args.text:
        print('Ready. To test an app, bring its window to foreground and add --window "name" --text "label".')
        return 0
    if sys.platform != 'win32':
        print('Window-level OCR requires Windows.')
        return 3
    if not (args.window and args.text):
        parser.error('--window and --text must both be given')
    import time
    if args.focus_delay > 0:
        print(f'Bring the {args.window!r} window to foreground now (Alt+Tab).')
        time.sleep(min(args.focus_delay, 20.0))
    from jarvisai.ui_automation.windows import WindowsUIAutomation
    result = WindowsUIAutomation().element_state(args.text, args.window, 'text')
    if not result.ok:
        print('State unknown:', result.error_code, result.message)
        return 4
    print('OCR/UIA result:', 'visible' if result.data['exists'] else 'opposite state observed',
          '(source:', result.data.get('source', '?') + ')')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
