# Stage 6.4EF — Final Windows Fixes (Round 3) Report

Baseline: `JarvisAI_Stage_6_4EF_Windows_Fixes2.zip`. Deliverable: `JarvisAI_Stage_6_4EF_Windows_Fixes3.zip`.
Scope: only the two remaining Windows failures. No feature work, no Stage 6.5A.

## 1. Sparse GGUF fixture (Windows, 2 GiB allocated physically)

### Root cause
The old `write_gguf()` did `FSCTL_SET_SPARSE` and then `fh.truncate(size)`. On Windows, Python's file/`os`
truncation goes through the C runtime, and the CRT extends a file by **writing zero bytes**. This explains both the
~358 s runtime and the 2,028,404,736 allocated bytes. Additional weaknesses in the old code:

- The sparse attribute was never read back; "`DeviceIoControl` returned non-zero" was treated as proof.
- `DeviceIoControl` had no `restype`, no `GetLastError()` was preserved on failure, and the handle came from
  `msvcrt.get_osfhandle()` on a *buffered* Python file whose header was still unflushed.
- No check of whether the volume supports sparse files; no post-creation allocation check.

I could not run NTFS here, so the root cause is derived from code inspection and the observed numbers, not from a Windows trace.

### Fix
New stdlib-only module `tests/sparse_file.py` (`create_sparse_file`, `allocated_bytes`, `SparseFileError`, `WinApi`,
`PosixApi`). The Windows sequence:

1. `CreateFileW(..., CREATE_NEW)`: our own handle, no CRT, never overwrites existing data.
2. `GetVolumePathNameW` + `GetVolumeInformationW`: require `FILE_SUPPORTS_SPARSE_FILES`.
3. `DeviceIoControl(FSCTL_SET_SPARSE)`: result checked, `GetLastError()` text/code kept in the exception.
4. `GetFileAttributesW`: `FILE_ATTRIBUTE_SPARSE_FILE` must really be set.
5. Only then write the header and extend with `SetFilePointerEx` + `SetEndOfFile` (no zero-filling), `FlushFileBuffers`.
6. `CloseHandle`; verify `os.stat().st_size == size` and `GetCompressedFileSizeW() < 1 MiB`.

Every kernel32 function has explicit `argtypes` and `restype`. Any failure (including `KeyboardInterrupt`) closes
the handle, deletes the file and raises `SparseFileError`. There is no fallback to a normal big file.
`tests/dev_context_helpers.py` now delegates to this module (`_mark_sparse` removed; nothing else referenced it).
Small GGUF fixtures are still written normally.

### Diagnostic
`scripts/windows_sparse_diagnostic.py [--size-gib 2]`: uses only its own temp directory, extends only after the
attribute is verified, prints logical/physical size, deletes in `finally`. Exit 0 = pass, 1 = failed safely, 2 = not Windows.

### Tests (`tests/test_gguf_sparse_fixture.py`, 17 tests)
Fake Win32 API recording call order, covering: correct order (extend only after verified sparse); volume without
sparse support; `DeviceIoControl` failure keeps the error code; attribute missing after API success; allocation above
limit; logical-size mismatch; unexpected exception and `KeyboardInterrupt` cleanup; header larger than size;
static checks that every kernel32 call has `argtypes`/`restype`, no CRT `truncate`/`msvcrt` in the Windows path and
`CREATE_NEW` is used; small-fixture path; 2 GiB logical-size + allocation test; large-metadata GGUF parsing.
Plus an opt-in real-NTFS test (`JARVISAI_TEST_REAL_WINDOWS=1`).

## 2. Agent browser-search test
Root cause (verified in source): `make_core()` passes `browser_check=None`, so `register_builtin` falls back to
`_browser_is_foreground`. On a real Windows desktop with a browser/foreground match the tool took the active-browser
path and the hermetic guard blocked real key sending → "Не удалось выполнить команду". Test isolation problem; production
`browser_search` was correct and is unchanged.

`tests/test_agent.py`:
- `test_browser_search_command_uses_search_results`: `browser_check=lambda: False`, fake senders; asserts URL, one opener call, no keys/text sent.
- New `test_browser_search_in_active_browser_types_into_omnibox`: `browser_check=lambda: True`; asserts `[["ctrl","l"],["enter"]]`, text `["котики и мемы"]`, no browser opened.
- New `test_browser_search_never_queries_real_foreground_window`: both branches with the real foreground check and real senders patched to raise.

## 3. Results actually obtained (Linux, Python 3.12, no PySide6)

| Command | Run | Result |
|---|---|---|
| `tests.test_gguf_sparse_fixture` | 17 | OK, 1 skipped (real-NTFS opt-in) |
| `tests.test_dev_context_testing` | 101 | OK, 1 skipped (Qt panel test, PySide6 missing) |
| `tests.test_agent.BuiltinToolTests` | 21 | OK |
| `tests.test_agent` | 98 | OK |
| `tests.test_stage64ef_windows_fixes` | 78 | OK, 3 skipped (real-Windows opt-in) |
| `compileall` (src, tests, scripts) | – | OK |
| `scripts/qss_lint.py` | 180 files | 0 problems |
| Previously fixed Qt tests | – | **Not run** (PySide6 unavailable here) |
| Full 1690-test suite | – | **Not run** (by design) |

## 4. Awaiting verification on the user's Windows PC
1. `python scripts\windows_sparse_diagnostic.py` (expect PASS, physical < 1 MiB, seconds).
2. `$env:JARVISAI_TEST_REAL_WINDOWS="1"; python -m unittest tests.test_gguf_sparse_fixture -v` (real NTFS test must pass).
3. `python -m unittest tests.test_gguf_sparse_fixture tests.test_dev_context_testing -v` (expect fast, 0 failures).
4. `python -m unittest tests.test_agent -v` (expect 98 tests, 0 failures).
5. The two Qt tests and `tests.test_stage64ef_windows_fixes` again.

If the diagnostic reports the volume as non-sparse (e.g. ReFS/exFAT/FAT32 temp dir), the fixture now fails loudly
and allocates nothing; point `TMP` to an NTFS drive.

Not claimed: sparse behaviour on NTFS has not been executed by me. The Windows path is logically unit-tested
with a fake API and statically checked, but real kernel32 behaviour awaits step 1–2.
