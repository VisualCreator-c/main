# Stage 4.4.1 — app.open integration fix

## What changed

- Registered the `app.open` tool in the built-in tool registry used by the GUI.
- `browser` / `web browser` opens `about:blank` in the Windows default browser through Python's `webbrowser` integration.
- Added safe, argument-free process launch mappings for Windows Explorer, Calculator, Notepad, Paint, Windows Terminal, Task Manager, Chrome, Firefox, and Edge.
- Unknown application names fail explicitly with `not_found`; arbitrary text is never passed to a shell.

## Why this was needed

The NLU already recognized commands such as `open the browser` and `открой браузер`, but the GUI registered only the original built-in tools. Since `app.open` was absent from the registry, the planner returned `Unavailable` and the assistant replied that the command was not available.

## Tests

The full test suite passes in the development environment. Actual Windows process launching still needs to be verified on the target Windows machine.

## Remaining scope

This does not implement the complete Stage 5 Windows Control Engine. Window management, keyboard/mouse automation, volume control, power actions, and other not-yet-registered tools remain unavailable until their dedicated executors are integrated.
