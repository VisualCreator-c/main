"""Read-only YouTube active-tab diagnostics, no keys/mouse, no browser navigation."""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from jarvisai.ui_automation.windows import WindowsUIAutomation  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description='Read the currently active YouTube tab URL (read only).')
    parser.add_argument('--delay', type=float, default=5.0,
                        help='Seconds to focus the YouTube browser (default: 5)')
    args = parser.parse_args()
    if not 0 <= args.delay <= 20:
        parser.error('--delay must be between 0 and 20 seconds')
    print(f'Switch to the YouTube browser window within {args.delay:g} seconds...')
    time.sleep(args.delay)
    result = WindowsUIAutomation().youtube_active_url()
    if not result.ok:
        print('UNCONFIRMED:', result.error_code, result.message)
        return 2
    print('Verified foreground browser URL:', result.data['url'])
    print('Window HWND:', result.data['hwnd'], 'PID:', result.data['pid'])
    print('This verifies the current page, not that the video is playing.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
