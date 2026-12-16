# Stage 4.4.4 — Window commands and voice-worker recovery

## Changes

- Registered the existing basic window intents in the built-in tool registry: maximize, minimize, restore, close, minimize all, and Alt+Tab. These use the native Win32 API and do not require pywin32. On non-Windows hosts they return `not_supported` instead of failing unexpectedly.
- Added a full voice-pipeline reset after an audio-loop exception or a lost microphone. The worker attempts to close the faulty capture stream, discards the wake recognizer, reopens the selected microphone with bounded backoff, and emits a fresh `waiting` state after recovery. A cleanup exception is logged but does not abort recovery.
- Isolated the audio frame loop and model housekeeping so a one-off PortAudio/Vosk/maintenance exception does not terminate the voice-worker process.
- The UI clears the transient `mic_lost` state after the microphone has successfully reconnected.
- File matching now splits CamelCase names (`SteamSetup.exe` → `Steam`, `Setup`) and recognizes common Russian phonetic spellings of English tokens including `тим`/`стим` → `steam`.
- Kept the exact Steam alias (`с тим`) and fixed Steam protocol launcher from Stage 4.4.3.
- Existing direct local answers for basic questions (identity, AI/person, origin, status, help) remain in place.

## Verification

- `python -m compileall -q src scripts tests`: passed.
- `python -m pytest -q`: **442 passed, 6 skipped**.
- Added regression coverage for the Steam transcript route, CamelCase English file names, active-window maximize, audio read failure recovery (including reopening a healthy replacement microphone), and microphone reconnect state.
- Real hardware behavior (Windows foreground-window APIs, microphone unplug/reconnect, Vosk wake sensitivity) still requires a final check on the target Windows PC.

## Updating an existing Windows checkout

The archive intentionally excludes `.venv` and downloaded Vosk models.

1. Extract the archive to a temporary directory.
2. Open its `JarvisAI` folder, select its contents, and copy them into the existing `C:\JarvisAI` folder.
3. When Windows asks about replacing files, allow replacement. Do not delete the existing `C:\JarvisAI` folder first. Because `.venv` is not in this archive, it remains in place during a normal folder merge.
4. Vosk models normally live outside the project at `%APPDATA%\JarvisAI\models\vosk`; this source update does not touch them.
5. Check the environment in PowerShell:

   ```powershell
   Test-Path C:\JarvisAI\.venv\Scripts\python.exe
   Test-Path "$env:APPDATA\JarvisAI\models\vosk\vosk-model-small-ru-0.22"
   Test-Path "$env:APPDATA\JarvisAI\models\vosk\vosk-model-small-en-us-0.15"
   ```

6. If the first check is `False`, recreate the environment by running `powershell -ExecutionPolicy Bypass -File scripts\dev_setup.ps1` from `C:\JarvisAI`. The Vosk model checks should still be `True` if they were installed under AppData.
