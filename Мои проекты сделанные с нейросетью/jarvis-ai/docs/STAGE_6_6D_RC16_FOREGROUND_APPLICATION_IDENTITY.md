# RC16 — application-level foreground confirmation

Based on JarvisAI Stage 6.6D RC15. The user's Windows screenshot shows the Cloudflare One Client window visually foreground, but `app.open` reports `focus_unconfirmed` at step 6. The screenshot alone does not prove the exact `GetForegroundWindow()` HWND/PID.

## Changes

- `winctl/api.py`: add read-only `get_foreground_info()` for the actual Win32 foreground HWND (including titled auxiliary/owned popups omitted by normal `EnumWindows`).
- `winctl/manager.py`: when focusing a **named application**, validate an alternate genuinely foreground window using known application process identity. A different HWND of the same app is acceptable; a different app or a browser tab with a matching title is not.
- Embedded UI child processes are only accepted after an **exact target title** and verified process ancestry via psutil (already a JarvisAI dependency). If ancestry cannot be inspected, confirmation fails closed.
- Explicit `window-ref:` targets retain strict HWND verification. Safety rules for window closing, keyboard, and clicking are unchanged.

## Validation

194 relevant unittest cases executed, 0 failures/errors, 5 skipped under Linux. Synthetic cases include alternative app popup, app second process, embedded child UI process, unrelated foreground app, browser tab, unfocused popup, and explicit window-ref. Real Windows 11 Cloudflare focus has NOT been verified in this environment.

## Windows test

1. Close JarvisAI and install `RC16_patch.zip` using its PowerShell installer. It preflights sha256, backs up changed files, and rolls back if regression tests fail.
2. Start JarvisAI in `C:\JarvisAI` and retry `открой клаудфлэр`, then `Геймерский режим`.
3. If it still says `focus_unconfirmed`, run:

   `cd C:\JarvisAI`

   `.\.venv\Scripts\python.exe scripts\window_focus_probe.py --window "клаудфлэр" --focus`

   Send the text of `Before`, `requested focus`, and `After`. This captures actual foreground title, process and selected HWND without modifying application files. Do not guess coordinates, use Alt+Tab blindly, or disable safety verification.

This patch only modifies Windows window focus discovery/verification. It does not modify the subscription limits, saved macros, OCR, YouTube logic, UI, or models.
