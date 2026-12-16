# Stage 4.4.3 — Steam voice alias and English filename matching

## Changes

- Russian STT variants `с тим`, `стим`, `стиим`, and `стимм` resolve to the canonical `steam` app id.
- On Windows, Steam is started through the fixed `steam://open/main` protocol URI. If the URI handler is unavailable, the launcher checks the standard Program Files and LocalAppData install locations. User-provided text is never passed to a shell command.
- File search drops command-description filler words (for example `с`, `файл`, `с английским названием`) from the query and compares English file-name tokens using an additional conservative pronunciation key. The original spelling is still preserved and exact matches retain priority.
- Examples covered: `с тим` → `SteamSetup.exe`, `баджет` → `budget.xlsx`, and `найди файл с английским названием budget.xlsx` → `budget.xlsx`.

## Regression checks

- Russian `открой с тим` routes to `app.open` with `app=steam`.
- Steam launch uses only the fixed Steam protocol URI in the Windows launcher.
- File search and NLU extraction cover phonetic Steam and explicit English-name phrases.

## Update note

The source ZIP deliberately does not contain `.venv` or downloaded Vosk models. When merging the `JarvisAI` folder into the existing `C:\JarvisAI` folder, these two local folders remain untouched. Do not delete the old project folder before merging.
