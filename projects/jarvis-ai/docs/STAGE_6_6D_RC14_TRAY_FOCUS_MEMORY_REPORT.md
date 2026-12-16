# Stage 6.6D RC14 — visible tray windows, focus, remembered app names

## Windows evidence
User screenshots show Cloudflare One Client displayed over Happ/JarvisAI, while `app.open` returns `focus_unconfirmed`. The memory list maps `клаудфлэр` to `Cloudflare One Client`. A screenshot cannot prove that Win32 *keyboard focus* was actually on that window, even if it was visible on top.

## Investigated causes and changes
1. Win32 enumeration previously excluded **every** owned popup (GW_OWNER) and every normal tool window (WS_EX_TOOLWINDOW), including some real, user-visible tray application panels. RC14 includes visible, titled, activatable auxiliary windows at least 240x160; tiny tooltips, `WS_EX_NOACTIVATE`, hidden/cloaked windows are still excluded. App matching continues to use window title and process identity.
2. `GetForegroundWindow` can return a popup's HWND rather than its root owner's HWND. RC14 verifies owner-root equivalence **and process identity**. It never declares an unrelated window foreground merely because it's topmost or visible.
3. A slow application UI transition can exceed RC13's six tenths of a second; focus polling now lasts approximately 2.1 seconds.
4. A remembered preference like `клаудфлэр = Cloudflare One Client` previously expanded the command to the official display name, but `resolve_app('Cloudflare One Client')` did not canonicalize it to `cloudflare`. RC14 recognizes exact known display names, not arbitrary substrings, so launch/window/OCR paths agree.
5. `scripts/window_focus_probe.py --window 'клаудфлэр' --focus` prints actual HWND, title, process and foreground status. It never moves the cursor or clicks; `--focus` requests the explicitly named window activation only.

## Verification
Portable targeted unit/regression suite: **207 tests, 0 failures/errors, 5 skipped** in Linux.
`PYTHONPATH=src:. python -m unittest tests.test_stage66d_rc14_tray_windows tests.test_stage66d_rc13_foreground_handle_and_activation tests.test_stage66d_rc12_spoken_window_targets tests.test_stage64e_windows tests.test_stage64ef_windows_fixes tests.test_stage66d_rc11_focus_fast_ocr tests.test_stage66d_rc6_universal_ui_verification tests.test_stage66d_generic_browser_media -q`

The real Cloudflare application, UAC/elevation differences and Windows foreground restrictions cannot be proven on Linux. This is a Release Candidate patch, not a guarantee of operation on every desktop app.

## Windows test instructions
1. Close JarvisAI. Install this patch on RC13 (the installer backs up changed files and rejects unfamiliar source hashes).
2. Run `cd C:\JarvisAI` then `powershell -ExecutionPolicy Bypass -File scripts\run.ps1`.
3. First test the individual `открой клаудфлэр` command, and observe whether the window gets keyboard focus.
4. For readable diagnostics run, from `C:\JarvisAI`:
   ` .\.venv\Scripts\python.exe scripts\window_focus_probe.py --window "клаудфлэр" --focus`
5. If the scenario still fails, share this diagnostic output and the exact on-screen error. Do not manually edit Windows registry or relax security checks.

The patch does not overwrite preferences, user scenarios, downloaded models or the UI design.
