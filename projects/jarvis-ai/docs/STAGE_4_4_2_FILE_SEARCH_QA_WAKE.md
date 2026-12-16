# Stage 4.4.2 — file search, basic questions, wake sensitivity

## Changes

- File-search phrases with explicit file/document wording or a recognizable extension are routed directly to `files.find` before the general intent classifier. Latin filenames and extensions are preserved by slot extraction.
- File matching now supports exact names, token/partial matches, transliteration and a small explicit set of common English filename words often returned phonetically by Russian STT (for example `бюджет` / `баджет` → `budget`, `инвойс` → `invoice`, `квотерли репорт` → `quarterly report`).
- Default search root is the current user's profile rather than only Desktop/Documents/Downloads. Hidden folders and common cache/system trees are skipped; search remains time-bounded.
- Basic identity/help/status questions are answered locally without a chat LLM: identity, AI/person distinction, project-author uncertainty, greeting/status and capabilities.
- Wake-only VAD receives a larger sensitivity bonus (`+0.20`) than command capture. Command sensitivity is restored when the listening phase starts; wake-word confidence thresholds and alias policy are unchanged.

## Regression checks

- `python -m pytest -q`: **435 passed, 6 skipped**.
- `python -m compileall -q src tests`: passed.
- Manual NLU checks: Russian/English file-search commands, Latin filenames/extensions, wake-prefixed identity questions, AI/person questions and help question routed as expected.
- Manual file-tool checks in a temporary profile: `баджет` → `budget.xlsx`, `инвойс` → `invoice.pdf`, `квотерли репорт` → `quarterly_report.docx`.
- Ruff was not installed in the validation environment.

## Windows validation still required

The code tests don't replace an actual microphone test on the user's Windows machine. After updating, test the wake phrase at normal speaking volume and run file searches for an actual filename in the profile. Searching other drives outside the user profile is not enabled by default.
