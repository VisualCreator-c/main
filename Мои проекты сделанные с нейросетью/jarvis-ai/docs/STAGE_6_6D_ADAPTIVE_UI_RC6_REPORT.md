# Stage 6.6D RC6 — adaptive UI verification and running-app detection

## User-reproduced problems

1. Happ displayed `CONNECTED`. An already-bound button was found and clicked; the
   power indicator changed to grey, but the workflow stopped at line 4 with
   `ui_unconfirmed` because a whole-window 48x48 thumbnail missed the tiny UI change.
2. With Happ disconnected, the scenario correctly entered the nested `else`, but
   `если клаудфлэр запущен` could not identify the Cloudflare process because
   `PROCESS_HINTS` listed no fixed executable for this application.

## General fixes (no hard-coded Happ coordinates)

- Button verification now checks the actual button's image region, not only the
  complete application window. It also accepts a **large** layout transition,
  provided it was not already happening before the click. Small unrelated
  animations and clock changes do not count. The outcome proves an observable
  *UI reaction*; it does NOT prove network connectivity or other external state.
- A short pre-click sample guards against animated buttons that change on their own.
- Workflow process checks consult a fresh `psutil` process list and use safe,
  word-aware aliases from the existing application catalog. Example:
  `Cloudflare WARP.exe` can match the user's generic "cloudflare" request without
  having to hard-code that executable. A second fallback checks windows of
  desktop applications but ignores browser title matches.
- OCR and window capture support up to ten million physical pixels (including
  a full 3840x2160 window); existing two-capture/tri-state OCR safeguards remain.
  Adaptive regional OCR and proportional binding continue to work as before.
- No changes to UI design, model selection, user data, subscriptions or saved macros.

## Tests performed in the build environment

- 75 OCR / button / app-detection tests passed, no failures.
- 72 workflow / window-control tests executed: 70 passed, 2 skipped.
- Python sources compiled; zip entries verified after creation.
- A full pytest run was attempted but did not finish within the Linux environment
  time budget (no clean complete-suite result). Do NOT claim full suite is green.
- Not tested on the user's Windows: actual Happ button click, Cloudflare WARP
  executable identity, screen reader DPI and installed PySide6 UI.

## Safety / limitations

- The new verification does not assume an action succeeded if nothing relevant
  visibly changed. `ui_unconfirmed` can still happen when the result is offscreen
  or hidden by a new foreground window; that is preferable to silently claiming
  that an external operation succeeded.
- The app-running condition answers whether the *program* is present, not whether
  its VPN/network connection is active.
- Screen inspection is bounded by 10 MP; 8K fullscreen windows, elevated dialogs,
  protected apps and anti-cheat surfaces are not universally automatable.
- For an unlabeled icon, an initial user-approved graphic binding is still
  required. Its coordinates are relative to its window and match is reverified.
- The RC6 installer accepts only the exact RC5 file hashes (or already-patched
  files), saves backups and stops if your `C:\JarvisAI` sources diverged.

## Windows instructions (existing installation at C:\JarvisAI)

1. Close JarvisAI. Download the RC6 patch ZIP into Downloads and extract it.
2. Run as a normal user in PowerShell:

   powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\Downloads\JarvisAI_6_6D_Adaptive_UI_Verification_RC6_patch\install_RC6.ps1" -ProjectDir "C:\JarvisAI"

   If your extraction path differs, provide its actual `install_RC6.ps1` path.
3. Reuse your existing RC5 graphic binding; it does NOT need to be recreated.
4. With Happ connected, run `Геймерский режим` from the start. The power icon
   should go grey and the workflow should advance past line 4.
5. With Happ disconnected, run again. Line 3 should take `else`; line 6 should
   correctly recognise a running Cloudflare client even when disconnected.
6. Check progress and copy any errors exactly. To diagnose OCR:

   cd C:\JarvisAI
   $env:PYTHONPATH="C:\JarvisAI\src"
   .\.venv\Scripts\python.exe -m jarvisai.vision.ocr_setup --check

Do not overwrite a locally edited source when the hash check fails. Instead
compare changes before merging. Backups are under `C:\JarvisAI\backups\RC6_<timestamp>`.
