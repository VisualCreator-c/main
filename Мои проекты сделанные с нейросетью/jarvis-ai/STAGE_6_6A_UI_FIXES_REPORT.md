# JarvisAI 6.6A — исправления интерфейса

- Перед отложенным удалением скрываются старые сообщения и индикатор генерации. Приветствие показывается сразу после подтверждения очистки. Повторный диалог об успешной очистке убран.
- В обоих чатах кнопка «Отправить» находится в правом нижнем углу поля ввода. Добавлена иконка отправки из общей палитры.
- При закрытом чате заголовок выровнен по центру голосовой области. Полная панель характеристик помещается в узком окне без наложения на заголовок.
- Ползунки настроек передают колёсико прокрутке страницы. Убрана устаревшая надпись об этапах 5–7 и устаревшее сообщение о статусе ИИ-чата во вкладке подписки.
- Журнал действий содержит таблицу, поиск по последним 100 записям и очистку всего журнала после подтверждения. Очистка удаляет только записи действий в SQLite.
- В инструментах разработчика убраны потолок 256 000 токенов и запрет превышать оценку по модели и памяти. Рекомендации и оценки сохранены. Для размеров выше диапазона ползунка есть ручное поле. Фактическую возможность запуска определяет llama.cpp. При ошибке запуска ранее рабочая настройка остаётся в конфигурации. Диапазон ручного ввода ограничен техническим форматом целого числа Qt и llama.cpp. Размер по умолчанию без ручной настройки — 4096.
- История ИИ-чата подбирается под активное окно модели с резервом для ответа. Лимиты последних 24 реплик, отдельных 20 000 символов на запрос к runtime и 60% окна убраны. Ограничения хранения истории и длины ответа сохраняются.

## Проверки

240 тестов прошли, 2 пропущены. Проверены чат, анимация, настройки контекста, подписки и запуск GUI в PySide6 offscreen. Дополнительно проверены фильтр журнала, сохранение истории чата после очистки журнала и игнорирование колеса ползунком. QSS lint проверил 185 файлов без замечаний. Проверка реального запуска моделей с увеличенным контекстом и запуска интерфейса на Windows остаётся на целевом ПК.

## Изменённые файлы

- src/jarvisai/chat/conversation.py
- src/jarvisai/chat/generation.py
- src/jarvisai/chat/local_models.py
- src/jarvisai/context_testing/planner.py
- src/jarvisai/context_testing/presenter.py
- src/jarvisai/context_testing/service.py
- src/jarvisai/i18n/dev_context_strings.py
- src/jarvisai/i18n/strings.py
- src/jarvisai/i18n/subscription_strings.py
- src/jarvisai/settings/schema.py
- src/jarvisai/storage/history.py
- src/jarvisai/subscription/presenter.py
- src/jarvisai/ui/dialogs.py
- src/jarvisai/ui/icons.py
- src/jarvisai/ui/main_window.py
- src/jarvisai/ui/pages/chat_page.py
- src/jarvisai/ui/pages/dev_context_card.py
- src/jarvisai/ui/pages/home.py
- src/jarvisai/ui/pages/jarvis_chat_page.py
- src/jarvisai/ui/pages/settings_page.py
- src/jarvisai/ui/widgets.py
- tests/test_dev_context_testing.py
- tests/test_stage64h_progress_install_thinking.py
- tests/test_stage66a_collapsible_chat.py
- tests/test_ui_smoke.py
