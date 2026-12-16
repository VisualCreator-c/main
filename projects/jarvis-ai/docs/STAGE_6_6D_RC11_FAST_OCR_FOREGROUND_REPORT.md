# JarvisAI Stage 6.6D RC11 — Foreground Launch & Faster OCR

Base: `JarvisAI_Stage_6_6D_Merged_Editor_RC10.zip`.

## Fixes

1. The application known-name catalog now recognises **Cloudflare One Client** as a Cloudflare alias, plus the documented GUI executable `Cloudflare WARP.exe` and legacy process names. The catalog resolves installed apps before using a documented executable fallback under `Program Files\Cloudflare\Cloudflare WARP`.
2. `app.open` now first focuses the existing matching window (instead of needlessly spawning another instance). On launching a new GUI, it waits for the actual window and verifies foreground state with `WindowManager.act('focus')`. If foreground cannot be verified (tray-only app, Windows focus restrictions, ambiguous windows), it returns `focus_unconfirmed` instead of falsely claiming success. UAC/elevated launches are not bypassed by focusing a pre-existing window. Fake application launchers used for tests remain headless.
3. `workflow.check_app` no longer assumes a vendor prefix alone proves process identity; e.g., `Cloudflare Tutorial.exe` must not be mistaken for the running client.
4. OCR now scans generic overlapping window regions **on the first screenshot** when whole-window passes yield no reliable status, rather than waiting for the second screenshot and then scanning both images. This improves real-world recognition latency for tiny `CONNECTED` labels. The second independent screenshot is still acquired when needed to infer absence; TRUE/FALSE/UNKNOWN and conflict checks remain active.
5. Added regression tests for foreground focus on existing/new apps, denied focus, elevation safety, Cloudflare aliases and vendor path fallback, and fast region-first OCR. Updated tests whose previous ordering depended on the slower algorithm.

## Validation performed

- Python 3.13 on Linux (non-Windows): 258 selected tests, 0 failed/errors, 12 skipped.
- Source syntax: `compileall` successful.
- Both ZIPs: Python `zipfile.testzip()` and entry content SHA-256 validation.

Not tested here: real Windows 11 foreground restrictions, Cloudflare 2026 client path/window process on the user's machine, real Tesseract latency on Windows and UIA. These need a short real-device test.

## Windows checks

First close JarvisAI, apply `install_RC11.ps1` from the patch to `C:\JarvisAI`, then launch:

```powershell
cd C:\JarvisAI
powershell -ExecutionPolicy Bypass -File .\scripts\run.ps1
```

With Cloudflare One Client already open, run the command `открой клаудфлэр`: the existing window should become foreground. With Cloudflare closed, run again: the program should start and get focus. Check that Windows has not prevented `SetForegroundWindow` and that the correct window is on top.

With Happ visible, run `Геймерский режим` and compare time spent on step 3. If Tesseract cannot prove text state, `UNKNOWN` is still correct and must not trigger the `иначе` branch.

Run focused tests:

```powershell
cd C:\JarvisAI
$env:PYTHONPATH = 'C:\JarvisAI\src'
.\.venv\Scripts\python.exe -m unittest tests.test_stage66d_rc11_focus_fast_ocr tests.test_stage66d_rc3_ocr_status_priority tests.test_stage66d_rc6_universal_ui_verification -v
```

## Safeguards

Installer validates the original RC10 SHA-256 of every changed file. It will NOT overwrite unknown local edits; it saves backups of each changed file and rolls back if tests fail. It preserves settings, license, learned button bindings, models, existing scripts, and workflow data. No downloads or elevated permissions required.
