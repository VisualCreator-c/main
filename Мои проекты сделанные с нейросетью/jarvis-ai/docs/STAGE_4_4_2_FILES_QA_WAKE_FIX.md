# Stage 4.4.2 — file search, basic Q&A, wake sensitivity

## Changes

- `files.find` now scans the user's full profile by default instead of only Desktop/Documents/Downloads. On Windows it also checks available drive roots while excluding system, application, cache, hidden, and already-scanned profile directories. Search has an 8-second time budget and returns ranked paths.
- File-name matching is case-insensitive and token-aware. It supports partial names, punctuation/underscore differences, and approximate Cyrillic-to-Latin transliteration for common spoken English names (for example, `бюджет` → `budget.xlsx`, `инвойс` → `invoice.pdf`).
- Explicit file-search phrases are routed to `files.find` before the statistical intent classifier. The file slot parser preserves English names and extensions in Russian commands.
- The Core answers a narrow set of basic identity/status questions locally: who it is, whether it is AI, who created it, and how it is doing. These are deterministic responses, not free-form LLM chat. The responses do not invent an author.
- In automatic STT language mode, the secondary installed Vosk model is tried when first-pass confidence is below 0.90 (previously 0.80), which gives mixed-language utterances a better chance of preserving English names.
- VAD is slightly more permissive only while waiting for the wake word. It returns to the configured sensitivity as soon as command listening begins. New-install defaults are mic sensitivity 0.65 and wake threshold 0.4.

## Verification

- `python -m pytest -q`: **435 passed, 6 skipped**.
- `python -m compileall -q src scripts tests`: passed.
- Ruff was not installed in the validation environment, so Ruff checks were not run.
- Real microphone behavior, SAPI5 playback, Windows file-system traversal, and wake-word reliability still require confirmation on the target Windows PC.
