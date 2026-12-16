# Stage 6.4C — AI chat integration of code recognition and execution

Final substage of 6.4. 6.4A (recognition) and 6.4B (execution engine) are **not rewritten**; the chat only uses their APIs.

## What the user sees
* The AI-chat composer has exactly one permanent action button: **«Отправить»** (Enter sends, Shift+Enter = newline).
  The old «Выполнить Python» button and the per-block run buttons are gone; no run / confirm button exists anywhere.
* Every typed message goes through `CodeAnalyzer` (6.4A) first, inside a worker thread.
* Code to run → an inline **execution card** (language, source, runtime, syntax result, code preview, status, stdout,
  stderr, exit code, duration, timeout/cancel state) and a normal assistant question:
  «Я обнаружил Python-код. Проверка синтаксиса пройдена. Запустить его?»
* The user answers in the normal input: «да / запускай / выполняй», «нет / не нужно», «отмена». The card only has a passive
  «Копировать код» button.

## Architecture (all logic is Qt-free and unit-tested: `jarvisai/chat/code_flow/`)
| module | role |
|---|---|
| `confirmation.py` | strict parser: the WHOLE message must be a short yes/no/cancel phrase (+ optional «2», «второй», «питон») |
| `cards.py` | `ExecutionCard` + `CardState`, redaction of secrets, output/code clipping for history |
| `controller.py` | `CodeChatController`: routing, pending-execution state machine, start/cancel/finish, restart recovery |
| `view.py` | `build_view()` — every card string; `split_message_segments()` for code blocks in bubbles |
| `setup.py` | builds `ExecutionEngine` from the shared `EntitlementService` |
| `ui/pages/exec_card.py` | `ExecutionCardWidget`, `MonoView` (thin Qt layer) |

### Routing of one user message
ordinary / explain / review / debug / plain "generate" → local LLM (never executes) · "write and run" → LLM, then the answer is
analysed as AI-generated code · code submitted / "run this" → card + confirmation question · ambiguous or invalid → clarification
question (+ card) · language without runtime → card "запуск не поддерживается" · FREE plan → card "недоступно на тарифе"
(plain pasted code still gets a model answer).

### Authorization (the rules that matter)
1. Only a message typed by the user reaches `parse_reply`; LLM output only goes to `analyze_generated_output` and can neither create nor resolve a pending request.
2. A pending request lives **in memory only** (never persisted) → nothing can be revived after a restart. TTL = `ExecutionConfig.approval_ttl_s` (300 s) → card becomes «Подтверждение истекло».
3. `yes` with no pending request is an ordinary chat message. Right after an expiry the user is told the confirmation expired.
4. Several pending requests, or an ambiguous reply → the app asks which one («да 1», «нет 2»).
5. On `yes` the controller re-checks code hash / fingerprint / message id, then calls the **existing** `engine.approvals.issue()` and `engine.start()`.
   The engine re-verifies entitlement, intent, runtime, syntax, HMAC-bound single-use approval. No second approval mechanism exists (tested).
6. AI-generated code **always** needs its own confirmation, whatever the original request said; comments/instructions inside code are never read.
7. While a program runs, other messages get «идёт выполнение… напишите «Отмена»» and are not forwarded to the model; «Отмена» stops the process.

### Threads
Analysis/preparation (`route`, `on_generated`) run in the existing `_ChatWorker` threads; the program runs in the 6.4B engine thread, a watcher
thread delivers the result through a Qt signal (queued to the GUI thread). `shutdown()` cancels the run, marks the card *interrupted* and
stops all callbacks; every cross-thread emit is guarded against destroyed widgets.

### History
New table `chat_exec_cards` (card JSON, anchored to `chat_messages.id`). Completed results are restored on start (inert, never re-run);
`running` → `interrupted`, unconfirmed → `expired` on start. Stored output ≤ 16 000 chars/stream, code ≤ 30 000, secrets redacted
(patterns + values of secret-looking environment variables); the environment itself is never stored. Clearing the chat history clears the cards.

## Known limitations
* The execution engine is **not an OS sandbox** (see 6.4B): approved code runs with the user's rights. The confirmation step is the safety control.
* Messages typed while a program runs are not answered by the model until it finishes (max 15 s).
* Several runnable blocks in one message: at most 3 cards, each confirmed separately; blocks are never chained.
* Real-PySide6 tests exist (`tests/test_stage64c_ui.py::RealQtChatTests`) but were **not run** in the development environment (no Qt available).
