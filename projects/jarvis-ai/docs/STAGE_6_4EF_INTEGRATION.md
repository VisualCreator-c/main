# Stage 6.4E + 6.4F — Unified Integration Snapshot

## Purpose

This directory is a deliberate merge of the separately developed Stage 6.4E Windows Control snapshot and Stage 6.4F Wake Word snapshot. It is not a simple ZIP overlay.

## Merge policy

- Stage 6.4E is the source of truth for application discovery, window control, NLU window-command parsing, tool planning, tool manifests, ambiguity handling, and window-specific responses.
- Stage 6.4F is the source of truth for voice activation, transcript preservation, wake-word state management, voice controller/worker integration, voice pipeline events, and the IPC wake-idle message.
- The Stage 6.4F i18n strings are retained because the Stage 6.4F controller references `voice.err.dispatch_failed`.
- Both stage-specific documentation and tests are retained.

## Important merged interfaces

Voice activation forwards recognized command text through `VoiceController.submit_text`, which reaches the existing CoreRunner/JarvisCore path. Jarvis Core then uses the Stage 6.4E NLU, AppCatalog, WindowManager, ToolRegistry, and Executor implementations.

The intended end-to-end flow is:

`Microphone → STT/Wake Detection → ActivationMachine → VoiceController.submit_text → CoreRunner → JarvisCore/NLU → ToolRegistry/Executor → AppCatalog or WindowManager → Result/Responder/TTS`

## Validation status

This merged archive is a source-level integration checkpoint. Mock-based and platform-independent tests can be run in this environment, but this document does not claim real Windows verification.

The following still require manual Windows testing:

- Physical microphone, Vosk, and SAPI5/TTS behavior.
- Standalone wake word followed by a separate command.
- Wake word and command in one utterance.
- Real Start Menu and Store application discovery.
- Real `.lnk` parsing.
- Launching installed applications.
- Window focus, minimize, maximize, restore, and graceful close.
- Multiple matching windows and clarification.

## Known limitations to retain for follow-up

- The Stage 6.4E report states that already-running applications are not yet detected reliably.
- The Stage 6.4E report states that ordinal clarification such as “first” is not yet supported.
- The Stage 6.4E report states that other commands in the same utterance may be lost after a clarification question.
- Windows windows belonging to elevated processes may be inaccessible without matching privileges.
- Store-app discovery may be slow on first catalogue construction.
- Real `.lnk` samples were not validated on Windows.
- The Stage 6.4F wake thresholds and timing were mock/synthetic-tested and need real speech calibration.
- Stage 6.4E notes that unnamed window commands may use legacy behavior, including an Alt+F4 fallback. Review and remove unsafe ambiguous close behavior before accepting the merged implementation for daily use.

## Source archives

- Stage 6.4E: `JarvisAI_Stage_6_4E_Windows_Control.zip`
- Stage 6.4F: `JarvisAI_Stage_6_4F_Wake_Word.zip`

The original archives are retained separately outside this merged directory.
