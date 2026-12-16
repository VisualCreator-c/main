# JarvisAI Stage 6.6D — merged bugfix / integration report

## Sources and merge

- **Source A:** `JarvisAI_Stage_6_6D_OCR_UI_State_Reliability_Fix(2).zip` (408 ZIP entries).
- **Source B:** `JarvisAI_Stage_6_6D_Full_Stability_AutoOCR_Fix.zip` by Claude (466 ZIP entries).
- Every file in source A exists in source B. Of the common files, 9 were intentionally modified by Claude; source B also contained 13 additional files (excluding directory records). No original file was absent from source B. This merged build uses source B as its base, retains source A's unchanged files, and includes the following additional fixes.

## Fixes on top of Claude's full stability build

1. **Tessdata precedence / real OCR self-test.** `resolve_tessdata()` now honours an explicitly configured `TESSDATA_PREFIX`, even if a system installation has more language files. A missing/empty explicit directory no longer causes silent fallback to a different system folder. The OCR repairer downloads missing models *into that explicit directory*, rather than into another directory ignored by the engine. Added regression covering repair with an explicit path; the real-Tesseract temporary-tessdata test passes on Linux.
2. **Safer OCR absence decisions.** An absence result without explicit opposite status (`DISCONNECTED`, etc.) requires legible OCR in at least two preprocessing variants on *each of two separately captured frames*, with a fresh foreground check between frames. A near miss or conflicting positive/negative evidence yields `UNKNOWN`. Processing the same single frame three ways is not considered independent confirmation. Setting `JARVIS_OCR_ABSENCE=strict` retains the conservative mode: no inferred absence.
3. **Jarvis Core context-budget overrun.** A full registry's JSON metadata previously exceeded a small 2K model context limit before conversation began. The Core now budgets against a compact tool-name/signature index when necessary, leaving the full tool registry and permission validation untouched. Context-compression regression with 60 commands passes.
4. **Visual button memory and verification.** Global look-alike search scans at a bounded resolution to avoid pathological memory usage on large captures. The Windows pointer is restored after a synthetic mouse click (also in the error path), reducing hover-only changes that could be mistaken for a verified click. Visual click results still require verification and can return `ui_unconfirmed`.
5. **File operations.** Copy/staging disallows Windows reparse-point junctions (in addition to symbolic links), preventing traversal outside the requested source folder.
6. **Test suite cleanup without hiding functionality.** Updated stale tests that asserted exact source formatting or hard-coded counts of chat buttons. Gui tests that exercise signals, geometry and user interaction now explicitly require real PySide6; previously they were falsely failing with fake Qt, whose methods and signals are inert. They are **skipped**, not claimed as GUI verification, in environments with only fake Qt. Added model-directory, repeated-screenshot OCR, visual-search bounds, pointer restoration and junction safety regression tests.

## Behavioural differences and limitations

- `TRUE` / `FALSE` / `UNKNOWN` remain distinct. Failure to read screen text must **not** drive the `иначе` branch. In non-strict mode, `FALSE` may still be inferred from two legible screen captures; this remains an OCR heuristic and **is not guaranteed safe for all application designs**. Use `JARVIS_OCR_ABSENCE=strict` for safety-critical workflows.
- Graphic buttons without accessibility labels require an explicit user-verified binding. `click_bound` is not proof of a successful connection change unless expected text or other meaningful UI change is observed; real Happ testing is still needed.
- No UI design or tariff limits were changed. PRO: 8 macro lines / 5 scenario lines / 20 nonspace chars; MAX: 25 / 20 / 35.
- Existing `docs/STAGE_6_6E_STABILITY_REPORT.md` is Claude's **historical** report and its exact test counts no longer describe this build. This merged patch is still **Stage 6.6D**, not a completed 6.6E.
- Win32 UI automation, actual `winget` installation/UAC, monitor DPI, live Happ clicking, microphone and real PySide6 event delivery require **real Windows tests**; no such success is asserted by this Linux build.

## Windows setup and validation

Use a **new folder** for the trial run, such as `C:\JarvisAI_Test`, rather than overwriting `C:\JarvisAI`. User data should be backed up before testing file macros.

```powershell
cd C:\JarvisAI_Test
powershell -ExecutionPolicy Bypass -File scripts\dev_setup.ps1
powershell -ExecutionPolicy Bypass -File scripts\run.ps1
```

On first start, approve OCR setup if offered. Tesseract should be installed only after user approval. After restart, check components:

```powershell
.\.venv\Scripts\python.exe -m jarvisai.vision.ocr_setup --check
.\.venv\Scripts\python.exe scripts\ocr_selftest.py
```

For Happ, make its window foreground, then run:

```powershell
.\.venv\Scripts\python.exe scripts\ocr_selftest.py --window Happ --text CONNECTED --focus-delay 5
.\.venv\Scripts\python.exe scripts\bind_button.py --label "Отключить" --window Happ --expect DISCONNECTED
```

Hover the graphical disconnect button when the binding script requests it. Try both branches of «Геймерский режим»; when the condition remains `UNKNOWN`, stop rather than clicking or assuming `FALSE`.

To enforce strict absence on the current PowerShell session:

```powershell
$env:JARVIS_OCR_ABSENCE = 'strict'
powershell -ExecutionPolicy Bypass -File scripts\run.ps1
```

If the system is already configured with `TESSDATA_PREFIX`, the repairer uses that location. Otherwise models are placed in JarvisAI's per-user app data folder. The app should not request elevated rights without the system's user-visible prompt.

Run all tests with **real PySide6 installed** on Windows before release:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

Check `ocr\diagnostics.json` in the JarvisAI user-data folder if OCR validation fails. Do not interpret fake-Qt tests or Linux mocks as verification of physical click behaviour.
