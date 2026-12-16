# Stage 5.0.2 — App Launch, Wake Word and Window Feedback

## Implemented

- App-name aliases cover ChatGPT Desktop, Claude/Claude AI, Happ, Cloudflare WARP (including common ASR/spelling variants), Minecraft Launcher, CMD, Windows PowerShell/PowerShell 7 and Windows Terminal.
- The existing application resolver still discovers other installed applications using Start Menu shortcuts, Windows `Get-StartApps`/AppsFolder identities, App Paths and uninstall metadata. It does not execute spoken text as a shell command.
- Start Apps discovery now resolves Windows PowerShell from `SystemRoot` if the GUI process has an incomplete `PATH`.
- CMD launches with `/K` and PowerShell with `-NoExit -NoLogo` in a new console, so the window remains available when JarvisAI itself was started as a GUI application.
- Explicit “run as administrator” requests use `ShellExecuteW("runas")`, which displays the normal Windows UAC consent prompt. Jarvis does not bypass UAC. Packaged Store applications may not support elevation; those requests must fail clearly rather than silently launch unelevated.
- `window.minimize_all` now treats an accepted Win+M shell fallback as successful. Windows can report special/owned windows as non-iconic even after the desktop has visibly minimized; that previously caused the contradictory spoken failure.
- Wake-word waiting uses a lower VAD absolute floor (`-58 dB`) and a small VAD sensitivity bonus only while waiting. Command capture restores the normal VAD floor. The default wake confidence threshold is `0.32`; the existing confidence and beginning-of-utterance checks remain enabled.
- “Close all tabs” is a distinct command that sends Ctrl+Shift+W only when a browser window is foreground. It closes the active browser window and all tabs in that window; it does not terminate every browser process/profile.

## Safety and limitations

- Application discovery is Windows-specific. Actual installed application names, Store identities and elevation behavior must be verified on the target Windows installation.
- UAC prompts remain under Windows/user control. Canceling the prompt is reported as a failed/declined elevated launch.
- Windows Store/MSIX applications generally cannot be launched elevated through the ordinary `runas` path. Jarvis must report that limitation.
- Win+M is a shell-level fallback. A success means Windows accepted the fallback shortcut; a few special windows may still report unusual state through `IsIconic`.
- Lower wake VAD thresholds improve quiet-word detection but may increase false VAD segments in noisy rooms. Wake matching still checks the recognized token, confidence and phrase position. Adjust the Wake Threshold slider in Settings if needed.

## Validation performed in the build environment

- Selected isolated suites (`test_voice_core`, `test_stage502_app_voice_browser`, `test_tool_catalog`, `test_entitlements`, `test_time_weather`): **145 tests passed**. The app/window test uses injected launchers, fake Win32 window APIs and mocked keyboard input; it does not launch applications, open URLs or send real input.
- `python -m compileall -q src/jarvisai scripts`: passed.
- Actual ChatGPT/Claude/Happ/Cloudflare/Minecraft installations, CMD/PowerShell windows, UAC prompts, physical microphones and browser windows were not available for validation in this Linux build environment.
