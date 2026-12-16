# Этап 6.4D — надёжность ИИ-чата и поток диалога

## Диагностика (по коду, воспроизведено без модели)
| Симптом | Причина | Где |
|---|---|---|
| Задача про электричество → вопрос о языке → «Python» теряет задачу | Сообщение-задача и вопрос-уточнение не запоминались (`remember=False`), «Python» уходил в модель как обычный чат без задачи | `chat_page._send_chat/_apply_route`, `controller.route` |
| «Пустой ответ» / «ответ не получен» | Все сбои сводились к одному тексту; Qwen3 по умолчанию «думает», при `max_tokens=512` рассуждения съедают лимит и `content` пуст (`finish_reason=length`) | `LocalModelManager.chat` |
| Обрезанный Фибоначчи | Жёсткий `max_tokens=512`; `finish_reason` не читался, обрыв выдавался за полный ответ | то же |
| Служебные сообщения в истории | Вопросы подтверждения сохранялись как обычные `assistant`-строки и после перезапуска попадали в контекст | `HistoryStore.add_chat_message` |
| Модальное окно в чате | `QMessageBox.information` в `_start_llm`, если модель не скачана | `chat_page` |
| Каскад таймаутов | После таймаута сервер (один слот) продолжал генерацию и блокировал следующий запрос | `chat()` |

**Не подтверждено без реальной модели:** почему «Как дела?» мог повторять приветствие. Контекст приложения построен правильно
(тесты проверяют payload), значит повтор — поведение модели 0.6B. Добавлены мягкие параметры сэмплинга
(`top_p=0.9`, `repeat_penalty=1.1`); их эффект нужно проверить на Windows.

## Что сделано
- `chat/generation.py` (новый, без Qt): виды сбоев `ChatErrorKind`, лимиты по модели (nano 1024 / lite 1536 / pro 2048 токенов,
  не больше половины контекста 4096), подгонка истории под бюджет (последнее сообщение пользователя не теряется), разбор ответа
  (`finish_reason`, `<think>`, `reasoning_content`).
- `LocalModelManager.chat_ex()` → `ChatResult(text, finish, truncated…)`; `chat()` осталась обёрткой над ним (совместимость
  Jarvis Core и code_recognition). Каждый сбой имеет `LocalModelError.kind`. После таймаута/обрыва сервер перезапускается.
  Отправляется `chat_template_kwargs.enable_thinking=false`; остатки `<think>` вырезаются. Диагностика — в `runtimes/…log`
  (вид сбоя, число токенов, длительность; без текста сообщений, ключей и переменных окружения).
- `CodeChatController`: запоминает задачу «напиши и запусти» без языка, ответ («Python», «питон», «на js») возобновляет её
  (`RouteResult.user_text/resumed`); несколько уточнений подряд (до 3), «отмена», новый длинный запрос, TTL 30 мин, `reset()`.
- `chat/conversation.py` (`ConversationLog`): в модель идут только реплики `kind="chat"`.
- `chat_messages.kind` (миграция `ALTER TABLE … DEFAULT 'chat'`, обратно совместима, идемпотентна). Старые строки читаются как `chat`.
- Страница чата: служебные ответы → `service`, ошибки → `error` (не в контекст), без модальных окон в обработке чата,
  понятные сообщения по каждому виду сбоя, при обрыве — пометка «напишите “продолжи”» и **карточка запуска не создаётся**.
- Безопасность исполнения не менялась: код от ИИ всегда требует «да» в обычном поле ввода, одна кнопка «Отправить».

## Тесты
```
set PYTHONPATH=src
python -m unittest tests.test_stage64d_reliability -v
python -m unittest tests.test_stage64a_detection tests.test_stage64a_extraction tests.test_stage64a_intent_analysis tests.test_stage64a_llm_safety tests.test_stage64a_validation tests.test_stage64b_authorization tests.test_stage64b_execution tests.test_stage64b_runner_regression tests.test_stage64b_runtime tests.test_stage64b_safety tests.test_stage64c_cards_history tests.test_stage64c_flow tests.test_stage64c_ui
python -m unittest discover -s tests -t .
```

## Известные ограничения / ручная проверка на Windows
- Ответ не стримится (запрос блокирующий, в рабочем потоке; UI не замирает). Стриминг — вне объёма.
- Работу `enable_thinking=false` на встроенной сборке llama-server и эффект `repeat_penalty` нужно проверить на реальной модели.
- Старые строки истории, сохранённые до 6.4D как обычные, нельзя отличить от служебных: они остаются в контексте.
- Реальные Qt-тесты (`RealQt*`) в среде разработки без PySide6 пропущены — прогнать на Windows.
