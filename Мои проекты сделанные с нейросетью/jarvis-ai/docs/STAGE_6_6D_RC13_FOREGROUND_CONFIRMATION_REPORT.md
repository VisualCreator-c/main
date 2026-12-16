# Stage 6.6D RC13 — foreground confirmation

## Bug reproduced from the user screenshot
Cloudflare One Client is visibly on top, but a workflow stops with `focus_unconfirmed` (`Приложение запущено, но его окно не удалось вывести на передний план`).

## Changes
1. **64-bit foreground HWND:** ctypes `GetForegroundWindow()` now uses `wintypes.HWND` instead of its implicit signed 32-bit return. `GetWindow()` also uses the pointer-sized return type. No application-specific coordinates are involved.
2. **Asynchronous focus verification:** `WindowManager` verifies the actual same HWND and process over seven 100-ms observations even if the immediate Win32 `SetForegroundWindow` result is False. An unrelated foreground window never counts as success.
3. **Avoid duplicate starts:** if a named application already has a matching window but focus is denied, `app.open` reports `focus_unconfirmed` instead of launching a second copy.
4. **Window aliases:** This full build incorporates the earlier RC12 shared resolver for spoken app names in window/OCR actions, allowing `клаудфлэр`/`Cloudflare One Client` to resolve consistently. The patch can upgrade RC11 or RC12 if its verified file hashes match.

## Safety
No blind click, mouse movement, process termination or forced foreground bypass. On genuine denial the workflow still stops rather than guessing. No visual changes. User state and models are not included or overwritten by the patch.

## Verification
`PYTHONPATH=src:. python -m unittest tests.test_stage64ef_windows_fixes tests.test_stage66d_rc13_foreground_handle_and_activation tests.test_stage66d_rc12_spoken_window_targets tests.test_stage66d_rc11_focus_fast_ocr tests.test_stage66d_rc6_universal_ui_verification tests.test_stage66d_generic_browser_media -q`: **162 tests; 0 failures; 3 skipped** in Linux; real foreground activation on Windows/Cloudflare not verified in this environment.

## Windows smoke test
Close JarvisAI first. Install RC13 patch and run `powershell -ExecutionPolicy Bypass -File scripts\run.ps1`. Open Cloudflare manually then issue `открой клаудфлэр`; it should focus without reporting a failure. Then test the full scenario and confirm that the next `если текст Отключено...` resolves the Cloudflare window. If it still fails, capture the new log: a real Windows focus restriction or different window ownership may remain.
