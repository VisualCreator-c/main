# Stage 6.6D RC18 — bounded app.open retry and worker-local diagnostics

## Grounded report
A user's standalone PowerShell `window_focus_probe.py --window "клаудфлэр" --focus`
returned `WindowOpResult(ok=True, action='focus', code='ok')` and changed the actual
foreground HWND from PowerShell to `Cloudflare One Client` (process `cloudflare warp.exe`).
By contrast, the workflow reported `focus_unconfirmed` even though the window was
visibly in front. These are distinct caller contexts. The standalone result does
not prove the workflow worker is granted foreground rights.

## Change (one production source file)
`src/jarvisai/tools/builtin.py`:
* On an already-running application's first `focus_denied`, retry once after a
  0.3-second delay; never relaunch it solely to bypass focus restrictions.
* In the post-launch `wait=True` path, retry a temporary `focus_denied` at most
  once; previously a `focus_denied` stopped the wait immediately.
* On persistent failure, inspect the actual foreground application and matching
  target window(s) **inside the workflow's own process/thread context**. Include
  the observed active title/process in the user-facing error and structured
  `active_title`, `active_process`, `active_pid`, `target_windows` result fields.
* `access_denied` and ambiguity remain immediate failures. A window's appearance
  above others never counts as keyboard foreground, and no simulated input,
  extra application instances, or unverified clicks are used.

## Verification
Linux unit subset: 133 tests, 0 failures, 2 skipped, including new RC18 tests.
The real Windows 11 foreground policy and Cloudflare GUI were not tested here.
This patch may resolve an asynchronous focus transition, but will still report
`focus_unconfirmed` when Windows genuinely denies the worker process foreground
activation. The in-scenario `active_title`/`active_process` fields identify that
case without the misleading positive standalone probe.

## Scope / compatibility
Based on RC17. Exactly one pre-existing source file changes. Added one regression
test file and this documentation. No changes to UI, workflows, OCR, subscriptions,
Happ, YouTube, installed models, saved workflows, or user data. The installer
preflights SHA-256, saves old source, runs unit tests if venv exists, and rolls
back the source if tests fail. Run tests in Windows with the project's existing
Python environment. A local Windows smoke test is required before marking RC18
verified for the user's setup.
