# JarvisAI Stage 6.6D RC12 — Window aliases and foreground OCR

## What was observed on Windows

In the 20-step Gamer Mode workflow, step 12 (`если текст Отключено в окне клаудфлэр есть:`) failed with `окно не найдено: клаудфлэр` although application launching/focusing had already used the canonical Cloudflare identifier.

## Root cause

`WindowsUIAutomation._window` previously matched names by lowercase substring against `apps.known.SEARCH_NAMES`. That table did not include Russian spoken names. The app-launching layer normalized `клаудфлэр` to `cloudflare`, but the UI-state layer did not.

## Changes

* The UIA window resolver now normalizes spoken application names through the existing `resolve_app` function, using the same identity as workflows and app.open.
* The Win32 WindowManager now also normalizes Russian/English app names, so `focus` and window-state tools resolve consistently.
* When a known application name matches only part of a window title, the process identity is checked to avoid accidentally selecting a browser document/tab. Multiple exact matching windows are still ambiguous rather than picked arbitrarily.
* A named-window OCR check that reports `window_not_foreground` may focus that verified application via WindowManager and retry once. If focus is denied, the result remains UNKNOWN. It does not guess FALSE or click anything.
* Added targeted tests for Cloudflare, Happ, multiple windows, a browser-title false positive, focus success and focus denial.

## Validation in the Linux container

* `python -m unittest tests.test_stage66d_rc12_spoken_window_targets -v`: 8 passed.
* The combined core/UIA/Windows/OCR tests: 123 run, 0 failures, 2 skipped (Linux-only restrictions).
* Two additional tests in `tests.test_ui_automation.JarvisInternalUiTests` require real PySide6 and cannot run here; they are not claimed as passed.
* Full test suite was not run for RC12, and actual Windows/Cloudflare/Tesseract integration was not tested here.

## Windows verification

1. Close JarvisAI. Install the patch via `install_RC12.ps1 -ProjectDir C:\JarvisAI` (installer checks hashes and backs up changed sources).
2. Launch JarvisAI through `scripts\run.ps1`, open Cloudflare One Client, keep it disconnected.
3. Test `если текст Отключено в окне клаудфлэр есть:` within the workflow with the Cloudflare window visible. If OCR cannot confirm it, Jarvis should return UNKNOWN, not take a false branch.
4. Test the condition again with Cloudflare in the background, and ensure the intended window is focused before OCR.
5. If it fails, gather the exact failure text, the window caption, and output of `scripts\ocr_selftest.py --window "Cloudflare One Client" --text "Отключено" --focus-delay 5`.

No UI/layout, subscriptions, model selection, or scenario limits were changed in this update.
