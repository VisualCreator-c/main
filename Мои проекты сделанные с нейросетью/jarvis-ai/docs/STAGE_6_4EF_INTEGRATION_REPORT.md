# Stage 6.4E + 6.4F — Integration Report

**Status:** source-level merge completed; Linux unit/regression test suite passed. Real Windows and microphone verification remains outstanding.

**Date:** 2026-11-13

## 1. Source archives

- Stage 6.4E: `JarvisAI_Stage_6_4E_Windows_Control.zip`
- Stage 6.4F: `JarvisAI_Stage_6_4F_Wake_Word.zip`

Both archives were full project snapshots with a largely shared base. They were not merged by blindly extracting one over the other.

## 2. Merge strategy

The Stage 6.4E archive was used as the base because it contains the later Windows-control, application-discovery, NLU, planner, tool-manifest, ambiguity-handling, and window-response changes.

The following Stage 6.4F files were overlaid from the 6.4F snapshot because they contain the wake-word implementation and IPC changes:

- `src/jarvisai/voice/activation.py` (F-only)
- `src/jarvisai/voice/controller.py`
- `src/jarvisai/voice/pipeline.py`
- `src/jarvisai/voice/wake.py`
- `src/jarvisai/voice/worker.py`
- `src/jarvisai/ipc/protocol.py`
- `src/jarvisai/i18n/strings.py`
- `docs/STAGE_6_4F_WAKE_WORD.md`
- `tests/test_stage64f_wake_activation.py` (F-only)

All Stage 6.4E-only application/window source files, NLU parser, tests, baseline data, and documentation were retained.

Stage 6.4E versions were retained for the shared non-voice integration files, including:

- `agent/core.py` — ambiguity becomes a clarification question and pending intent.
- `agent/nlu/__init__.py` and `agent/nlu/slots.py` — window command parsing and application-name normalization.
- `agent/planner.py` — named window targets and `window.list` planning.
- `agent/responder.py` — window-specific success and error messages.
- `tools/builtin.py` — AppCatalog and WindowManager-backed tool handlers.
- `tools/catalog.py` — window tool manifests and `window.list` registration.

## 3. Merge conflict found and resolved

The first combined Stage 6.4F focused test run exposed one compatibility conflict:

- Stage 6.4E had shortened `Responder._WAKE_ACKS` and removed the exact RU/EN acknowledgement strings required by Stage 6.4F's vocabulary compatibility test.
- The Stage 6.4F voice controller uses its own fixed acknowledgement text, but the shared Core vocabulary still needs to retain the established phrases.

The following phrases were restored to `Responder._WAKE_ACKS` while keeping all Stage 6.4E window-specific response additions:

- Russian: `Я здесь, слушаю вас.`
- English: `I'm here, listening.`

After this change, the Stage 6.4F test module passed completely.

## 4. Unified command flow

The integrated intended flow is:

`Microphone → STT/Wake Detection → ActivationMachine → VoiceController.submit_text → CoreRunner → JarvisCore.handle → NLU → Planner → ToolRegistry/Executor → AppCatalog or WindowManager → Responder/TTS`

This preserves Stage 6.4F's activation/transcript logic while allowing Stage 6.4E's deterministic NLU and Windows tools to process the command.

## 5. Verification performed

Environment: Linux sandbox, Python 3.13. No physical Windows microphone, Vosk model, SAPI5, or Windows desktop was available.

| Verification | Result |
|---|---:|
| `python -m compileall -q src tests` | Passed |
| Stage 6.4E NLU/apps/windows tests | 87 run; 85 passed; 2 Windows-only skipped; 0 failed |
| Stage 6.4F activation tests | 48 passed; 0 failed |
| Voice core / IPC / integration regression | 172 passed; 0 failed |
| Full safe `unittest discover` suite | 1,608 tests; 1,585 passed; 23 skipped; 0 failed |

Full-suite command:

```bash
PYTHONPATH=src python -m unittest discover -s tests -t .
```

The full test suite completed in approximately 41.6 seconds.

The suite emits expected diagnostic logs for tests that deliberately simulate failures. These were not test failures.

## 6. Not verified on real Windows

The following must still be checked manually on the target Windows PC:

- Physical microphone capture.
- Real Vosk wake-word recognition and command transcription.
- SAPI5 or the configured Windows TTS voice.
- Wake-word timing with natural speech and pauses.
- Real Start Menu and registry application discovery.
- Real Microsoft Store/packaged application discovery.
- Real `.lnk` parsing against ordinary Windows-created shortcuts.
- Launching real installed applications.
- Focusing/minimizing/maximizing/restoring real windows.
- Graceful close behavior, including applications with unsaved documents.
- Multiple matching windows and clarification.
- Elevated windows and expected access-denied reporting.

The two `RealWin32Smoke` tests are expected to skip outside Windows.

## 7. Known limitations retained from the stage reports

- Already-running applications are not reliably detected by the Stage 6.4E implementation; this should be addressed in a follow-up before treating application launch as fully polished.
- The `.lnk` parser was tested against synthetic shortcuts produced by the same code, not a representative set of real Windows shortcuts.
- First-time Store application discovery may be slow due to PowerShell-based discovery; review the 15-second `app.open` timeout on a real machine.
- Clarification currently expects an application name or part of a window title; ordinal answers such as “first” are not yet supported.
- Additional commands in the same utterance may be lost after a clarification question.
- Elevated windows may be inaccessible to a non-elevated JarvisAI process.
- Mixed-language utterances may produce a response in the language selected by Core's existing language detection.
- Unnamed window operations retain legacy active-window behavior. The old close path may use Alt+F4 as a fallback after close requests. Verify this explicitly; never use an unnamed close operation when the foreground window is not the user's intended target.
- Stage 6.4F wake thresholds and timing were calibrated with synthetic/mocked input, not natural speech on the actual microphone. A pause after the wake word may cause the acknowledgement to overlap the beginning of the next command.
- If Jarvis Core is already busy, a new recognized phrase may still be ignored according to existing behavior.
- AI Chat microphone independence is tested structurally, but a dedicated in-chat microphone UI was not found in the Stage 6.4F source snapshot and was not implemented by that stage.

## 8. Files and archive hygiene

Both original stage-specific source changes, tests, reports/docs, and baseline data are retained. Python bytecode caches created during testing are excluded from the integrated archive.

No `.venv`, downloaded GGUF model weights, Vosk model weights, user settings, chat history, or private signing keys are included.

## 9. Acceptance status

This is a **merged Linux-tested integration checkpoint**, not a fully Windows-verified release.

It is suitable as the unified source baseline for the next development work, provided the known limitations and manual Windows verification steps are retained in the roadmap.
