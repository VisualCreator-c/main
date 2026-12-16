# Stage 6.4F — Wake word и голосовая активация

## Что изменено
* `voice/activation.py` (новый, чистый модуль): `parse_wake_utterance` (извлечение команды после «Джарвис/Jarvis»),
  `ActivationMachine` (явные состояния IDLE → WAKE_DETECTED → LISTENING_FOR_COMMAND → SPEAKING_ACK → PROCESSING → COOLDOWN),
  `WAKE_ACK_TEXT` («Я здесь, слушаю вас.» / «I'm here, listening.»).
* `voice/pipeline.py`: событие `wake_idle` (после wake-word нет речи команды дольше `wake_command_window`=0.8 с, не считая
  паузы конца wake-сегмента); в событии `wake` теперь `lang`; запасная команда из wake-распознавателя (режим free),
  если повторное распознавание хвоста пустое.
* `ipc/protocol.py`, `voice/worker.py`: сообщение `voice.wake_idle`, поле `lang` в `voice.wake`.
* `voice/controller.py`: решения принимает `ActivationMachine`; дедупликация, один ack, watchdog, защита от сбоев TTS/диспетчера.
* `agent/responder.py`: две требуемые фразы добавлены в словарь подтверждений; i18n — `voice.err.dispatch_failed`.

## Точки интеграции для Stage 6.4E
Голосовой слой передаёт очищенный текст только в `VoiceController.submit_text` → `CoreRunner` → `JarvisCore.handle`.
Он не знает про инструменты Windows, NLU, ToolRegistry и права тарифов (проверки остаются в Executor).
6.4E можно вливать независимо: файлы 6.4E не затронуты.
