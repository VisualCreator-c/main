# JarvisAI Stage 6.6D — RC5, visual button binding stability

## Reproduced symptom (Windows, user screenshot)

Step 3 `если текст CONNECTED в окне Happ есть` passed with RC4.
Step 4 `нажми Отключить` failed: "Привязанная кнопка не найдена в окне
(изменился вид или раскладка)" even though `bind_button.py` printed
`OK: button bound.`

## Fix

- The old binder saved the **hovered** button image; that appearance can vanish
  as soon as the user moves back to JarvisAI to run the scenario. RC5 moves
  the mouse temporarily to an opposite corner of the *same* window, waits for
  hover styling to settle, captures the normal appearance, and restores the
  original cursor position. No click is made during binding.
- UI Automation may expose a parent pane instead of a small unnamed icon.
  RC5 rejects oversized/off-centre UIA rectangles and uses a small
  cursor-centred region instead of hashing an entire large container.
- Binding is visually checked before being saved; blank or duplicate-looking
  regions are not accepted.
- Added `scripts/verify_button.py`: safe visual verification of a stored
  binding **without clicking**. It prints match confidence or a failure reason.
- Existing `click_bound` requires a unique matching picture, the expected
  application/window and an uncovered point, and still verifies a visible
  post-click change. There is no hard-coded Happ coordinate.

Old stored signatures are not migrated automatically because only a hovered
12×12 patch is persisted; guessing a replacement would be unsafe. Run the
binding command again **once** after applying RC5.

## Windows instructions (existing C:\JarvisAI)

1. Close JarvisAI. Apply the small RC5 patch using `install_RC5.ps1`.
2. Keep Happ connected, hover precisely over its power icon while binding:

   cd C:\JarvisAI
   .\.venv\Scripts\python.exe scripts\bind_button.py --label "Отключить" --window Happ --delay 8

3. Verify without clicking (move cursor away from icon before the countdown ends):

   .\.venv\Scripts\python.exe scripts\verify_button.py --label "Отключить" --window Happ --delay 5

4. If verification shows `OK: button found`, rerun the scenario from step 1.
5. If verification fails, do NOT force a click; share its error and match
   confidence for diagnosis. Rebinding may be necessary if the UI layout changed.

## Verification limitations

Unit/integration tests run in Linux with fake screen/UIA implementations.
The actual Happ app, mouse hover, DPI, window capture and click must be
retested on the user's Windows PC. PySide6 was not run on Windows here.
