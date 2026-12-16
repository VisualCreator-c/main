# Stage 4.8 — Windows controls, Minecraft, screenshots, history and system information

## User-facing additions and fixes

- `app.open` rejects missing/blank names before any string operation or launch lookup. Packaged Minecraft Launcher and Minecraft Store entries can be launched through the Windows Start Apps index (`shell:AppsFolder`); conventional Java Launcher executable locations remain supported.
- `window.close` closes the active window with `WM_CLOSE`, then falls back to `Alt+F4` if Windows rejects the message. `window.minimize_all` continues to use `Win+M`. Named-app closing sends graceful window-close requests and does not force-kill processes.
- `system.performance` opens Windows Task Manager. Windows does not expose a stable documented command-line selector for its Performance page; Jarvis tells the user to select Performance in Task Manager's left navigation. `system.info` reports available CPU, RAM, GPU, disk and OS details. Missing hardware data is omitted rather than fabricated.
- Screenshots use the configured working directory, under `Screenshots/`. If no custom working directory is selected, the existing `Desktop/JarvisAI Screenshots` fallback is preserved. The screenshot handler verifies the PNG file before returning success and opens Explorer with the saved item selected when running on Windows.
- Voice confirmation for screenshots and file search uses the filename only. Full paths remain in tool result data/UI where appropriate, not in synthesized speech.
- Context compression now calculates capacity after fixed tool-description overhead and pinned instructions. This prevents the summary from overflowing a small configured context window while keeping the full SQLite history intact.
- Chat history can be cleared from the Chat page. Clearing removes persisted Core conversation entries and active in-memory context; it intentionally preserves the separate action audit (`core_actions`).

## Conversation memory model

`%APPDATA%\\JarvisAI\\history.db` stores the Core conversation log locally. It is not automatically reloaded into the active context after restart, so it is a persistent transcript/audit source rather than long-term semantic memory. The Core can use the current session context. The Chat page shows the saved conversation-entry count and provides a confirmation before clearing conversation history. The action log is preserved when conversation history is cleared.

## Free plan boundary

All additions are local deterministic Core tools and rules. No cloud LLM, subscription-only model, autonomous browser agent, payment action or Max Agent capability is introduced.

## Verification

The automated suite covers NLU routes, app launch failure on `None`, Minecraft packaged-app launch routing, active-window close fallback, system performance registration, CPU/RAM intent extraction, working-directory screenshots, screenshot verification and voice path suppression, history clearing and context compression. Windows-specific APIs are verified with mocks on the development host; final microphone, Explorer, Task Manager, Minecraft and hardware probing must still be tested on the target Windows PC.
