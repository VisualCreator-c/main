# Unified baseline: Stage 1 Runtime v4 + Stage 6.4A

This project archive is based on the complete Stage 6.4A Code Recognition tree. A path-by-path comparison against `JarvisAI_Stage_1_Runtime_Candidate_Fix_v4.zip` confirmed that every regular file from the runtime v4 archive is present in Stage 6.4A. The Stage 6.4A version of shared files is retained because it contains subsequent changes (notably the trusted `system_prompt` extension in `chat/local_models.py`). No older Stage 1 files were overlaid onto newer files.

The runtime candidate fix is present: all `llama-server.exe` candidates are inspected, PE/required-file checks happen per candidate, candidates are tried through smoke tests, and the old 50 KB heuristic is replaced by a 4 KiB minimum structural floor. Tests include the valid 9,728-byte synthetic executable and candidate fallback cases.

The same tree includes the Stage 6.4A `chat/code_recognition` package and its five test modules. Code recognition is analysis-only; code execution is intentionally deferred to Stage 6.4B.

Verification in the build environment: full `unittest` suite, 1,105 passed and 15 skipped; `compileall` successful; NLU evaluation 99.4% intents / 100% slots. This is not a substitute for real Windows, PySide6, microphone/Vosk, runtime binary, or real local-model testing.
