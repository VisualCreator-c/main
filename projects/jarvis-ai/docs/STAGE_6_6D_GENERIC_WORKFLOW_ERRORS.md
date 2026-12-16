# Stage 6.6D — Generic Workflow Error Reporting (targeted patch)

Source: `JarvisAI_Stage_6_6D_Universal_Browser_Media_UI.zip`.

## Intent

- A workflow is a user-defined sequence, **not** an application-specific template.
- No application, website, media platform or fixed number of steps is required.
- Preserve existing UI, routes, tool implementations, licensing, voice recognition, and successful workflow behavior.

## Changes

1. `src/jarvisai/workflows/diagnostics.py` (new): app-independent error categories based on the existing `ToolResult.status` and error codes; step numbering and source-line identification.
2. `src/jarvisai/workflows/service.py`: execution failures now include the command and step number out of the actual compiled action count. The same general category and tool-provided detail are written into the existing run history; subsequent actions still stop and remain skipped.
3. Recompilation failures for previously saved workflows are now recorded in run history, including the offending source line. This covers tool availability/config changes after a workflow was saved.
4. Unexpected Python errors are logged for diagnosis, while the user sees a safe generic internal-error message rather than a raw exception.
5. `tests/test_stage66d_general_workflow_errors.py` (new): cases with 1, 2, 4, 8, 17 and 30 commands, multiple tools, missing objects, unconfirmed UI, unavailable tool and no browser/Happ/YouTube dependency.

Example failure format:

`Шаг 3 из 8 — «открой блокнот»: Не удалось подтвердить результат действия: Окно не появилось`

The format is independent of specific apps or services. Successful steps and existing conditional execution retain their previous behavior.

## Explicitly unchanged

- **All UI files** (including `macros_page.py`, `chat_page.py`, layouts, styles, animation and labels).
- `MacroContext`, including current optional integrations and their existing limitations.
- Browser/media/Happ tools and application routing.
- `WorkflowStore` schema and history UI rendering.
- MAX_COMMANDS=30, MAX_STEPS=100 and existing permission/confirmation rules.

## Verification

- 57 targeted tests passed: workflow execution, contextual media, generic browser/media, generic error cases.
- Expanded sample: 152 tests with one **pre-existing** static UI assertion failure (`chat_page.py` counts six `QPushButton()` rather than the expected five); all other tests passed. File byte-for-byte equals the input ZIP.
- `compileall` succeeds.
- PySide6 unavailable in this Linux environment, therefore graphical Windows integration and the physical microphone were not tested.

## Out of scope

This patch improves error reporting but does **not** make an unsupported UI automation action work automatically. User-specific integrations remain optional. Broader general-purpose UI planning and verification would be a separate, tested change, not an unrequested interface redesign.
