# Stage 4.9.3 — Windows command and voice reliability

## Window close

The close handler sends a bounded `WM_CLOSE` request, then `WM_SYSCOMMAND/SC_CLOSE`. For named application windows it may restore/focus the target (using temporary thread-input attachment where Windows allows it) before trying Alt+F4. It never terminates the process. Apps can refuse close because of unsaved changes, modal dialogs, or integrity-level restrictions; those outcomes must be reported as unconfirmed rather than success.

## Close application by name

Known applications use curated aliases. An explicitly named unlisted application may match an exact process executable stem. Minecraft Launcher remains special-cased so a generic `Minecraft.exe` game process is not closed just because the user asked to close the launcher.

## Minimize all

The handler tries `SW_MINIMIZE`, `SC_MINIMIZE`, `SW_FORCEMINIMIZE`, then Win+M. It checks remaining visible, non-iconic windows and returns `partial_minimize` if Windows or an application refuses. It does not kill or suspend processes.

## UI Automation

Element lookup favors actionable controls over decorative text. If the matching element is a nested text label, the adapter looks for an actionable parent. Invocation tries InvokePattern, SelectionItemPattern, LegacyIAccessible default action, then a click fallback. Ambiguous matches remain errors; the adapter does not guess between equally ranked controls.

## Voice pipeline observability

A `VOICE_WAKE` event immediately changes the UI state to listening because the worker has already started command capture. Logs distinguish `wake accepted`, `voice-state`, `voice-final` / `voice-timeout`, `Core route`, and `tool-result`. The worker log records only final text length, language, purpose and confidence, not the utterance itself.

## Validation

Automated suite: 517 passed, 6 skipped, 61 subtests passed. `compileall` passed. Manual NLU evaluation: 99.4% intent accuracy over 162 phrases and 100% slot extraction over 84 slot-bearing phrases. Native window actions and wake-word behavior still require verification on the target Windows desktop; fake Win32/UIA tests cannot guarantee that every protected, elevated, hung or custom-rendered window will respond.
