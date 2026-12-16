# JarvisAI Stage 6.6D — RC17 Window Focus Reliability

## Scope

This is a small update from **RC16**. It changes only:

- `src/jarvisai/winctl/api.py`
- `src/jarvisai/winctl/manager.py`

New regression tests:

- `tests/test_stage66d_rc17_focus_activation.py`

The other code paths (OCR, Happ button binding, workflow parser, UI, model downloads, licensing, PRO/MAX limits, media and YouTube queue) are unchanged from RC16.

## Issue

In the Windows desktop workflow, the Cloudflare One Client window was moved above Happ and JarvisAI but `app.open` still returned `focus_unconfirmed`. **Being above the other windows in the Z order does not guarantee real keyboard focus.** Windows may refuse `SetForegroundWindow` for a background command worker. Additionally, several native Win32 APIs were used without explicit pointer-sized ctypes signatures, which can mishandle `HWND` and `HANDLE` values on 64-bit Windows.

## Changes

1. Explicit Win32 signatures for `BringWindowToTop`, `GetWindowThreadProcessId`, `AttachThreadInput`, `SetActiveWindow`, `WindowFromPoint`, `CloseHandle`, and other functions involved in focus and pointer operations.
2. Attempt foreground activation normally. If Windows denies it, retry once using temporary input-thread attachment; immediately detach on exit. No registry changes and no change to the system-wide foreground lock timeout.
3. Detect the OS-confirmed relationship between an application's selected window and an owned UI popup, including cross-process GUI surfaces. Do not accept another application's similarly titled window or a browser tab.
4. **Last resort for a previously matched, known, non-browser application:** validate that an unobstructed point is in its native `HTCAPTION` title bar, and only then send one click to activate that window. Preserve cursor position where possible. Never click client content, a close button, a tooltip, an obscuring window or arbitrary screen coordinates. Do not click when mouse buttons/modifier keys are held.
5. Always verify the foreground window after an attempted activation. If Windows still refuses the switch, keep `focus_denied` and do not claim a successful action.

## Testing

- Focus and pointer signature unit tests on Linux with mocked native APIs.
- Pre-existing window manager, Cloudflare and foreground regression tests, including cases that must fail safely.
- Windows 11 and real Cloudflare One Client **must still be checked on the user's machine**. Windows is allowed to reject an attempted foreground switch. A static screenshot is not proof of keyboard focus.

## Test results (Linux, Python 3.13)

- Complete suite: **2364 tests**, **1 failure**, **80 skipped** (2283 passed).
- The single failure is the **pre-existing** `tests.test_stage64e_nlu.ExistingBehaviourSnapshot.test_no_unintended_changes` expectation for the phrase `run code` (`code` versus `vscode`). The same test fails on unmodified RC16; RC17 did not touch NLU.
- Focus/window/automation targeted suite: **205 tests**, no failures, 5 skipped.
- YouTube queue targeted suite: 10 tests, no failures.
- No physical Windows foreground interaction can be executed in the Linux environment.

## Windows installation

1. Exit JarvisAI. Do not overwrite its installation folder with the full ZIP while it is running.
2. Install `JarvisAI_6_6D_Foreground_Reliability_RC17_patch.zip` using `install_RC17.ps1 -ProjectDir C:\JarvisAI`. Installer checks the SHA-256 of the RC16 source files before replacing them and saves backups.
3. Start with `powershell -ExecutionPolicy Bypass -File C:\JarvisAI\scripts\run.ps1`.
4. With Happ disconnected and Cloudflare One Client installed, run the gamer workflow. Verify it gets past `открой клаудфлэр` and then checks its status.
5. If activation is still rejected, run `C:\JarvisAI\.venv\Scripts\python.exe C:\JarvisAI\scripts\window_focus_probe.py --window "клаудфлэр" --focus` and capture the output. The diagnostic reports Windows' actual foreground HWND, process and selected target; do not rely on window overlap in a screenshot.

## Compatibility and limitations

- Supported target: Windows 10/11 x64. Python 3.12 is preferred; the user's Python 3.15/comtypes warning is independent of this patch.
- Unit tests on Linux cannot prove a physical Windows focus transition, protected desktop, UAC state, or a click on a Cloudflare window with a custom-drawn title bar.
- A verified nonclient caption is essential for the fallback; a completely custom frameless window may not offer one. In that case, RC17 intentionally refuses a blind click.
- On an OS-level focus denial, JarvisAI will continue reporting `focus_unconfirmed` rather than misreporting success. This is not a guarantee of universal focus bypass.
