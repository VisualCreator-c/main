"""Stage 6.4D: понятные и действенные сообщения об ошибках локальной модели и об обрыве ответа."""
from __future__ import annotations

REL_RU = {
    "chat.err.not_installed": "Модель ещё не скачана. Нажмите «Скачать модель», дождитесь окончания и отправьте сообщение снова.",
    "chat.err.not_ready": ("Локальный движок не готов: он не запустился или не успел загрузить модель. Подождите немного и "
                           "повторите; если не помогает — проверьте свободную оперативную память и закройте тяжёлые программы.\n{error}"),
    "chat.err.timeout": ("Модель не ответила за отведённое время. Движок будет перезапущен автоматически. Повторите запрос "
                         "или задайте его короче."),
    "chat.err.empty": "Модель вернула пустой ответ. Отправьте сообщение ещё раз или переформулируйте его.",
    "chat.err.stopped_empty": ("Генерация остановилась до появления текста (лимит ответа исчерпан). Повторите запрос "
                               "или задайте его короче."),
    "chat.err.request_failed": ("Не удалось связаться с локальным движком. Он будет перезапущен при следующем сообщении. "
                                "Повторите запрос.\n{error}"),
    "chat.err.invalid_response": "Локальный движок вернул неразборчивый ответ. Повторите запрос.\n{error}",
    "chat.err.not_allowed": "Эта модель недоступна на текущем тарифе. Выберите другую модель.",
    "chat.err.other": "Не удалось получить ответ локальной модели.\n{error}",
    "chat.truncated.note": ("Ответ оборван: достигнут лимит длины. Напишите «продолжи», чтобы получить остальное."),
    "chat.truncated.no_run": ("Код оборван лимитом длины, поэтому я не стал предлагать его запуск. Попросите написать "
                              "программу короче или напишите «продолжи»."),
}
REL_EN = {
    "chat.err.not_installed": "The model is not downloaded yet. Press \"Download model\", wait for it to finish and send the message again.",
    "chat.err.not_ready": ("The local engine is not ready: it failed to start or has not finished loading the model. Wait a "
                           "moment and retry; if it persists, check free RAM and close heavy programs.\n{error}"),
    "chat.err.timeout": "The model did not answer in time. The engine will be restarted automatically. Retry or make the request shorter.",
    "chat.err.empty": "The model returned an empty answer. Send the message again or rephrase it.",
    "chat.err.stopped_empty": "Generation stopped before any text appeared (output limit used up). Retry or make the request shorter.",
    "chat.err.request_failed": "Could not reach the local engine. It will be restarted on the next message. Retry.\n{error}",
    "chat.err.invalid_response": "The local engine returned an unreadable answer. Retry.\n{error}",
    "chat.err.not_allowed": "This model is not available on the current plan. Choose another model.",
    "chat.err.other": "Could not get an answer from the local model.\n{error}",
    "chat.truncated.note": "The answer was cut off by the length limit. Write \"continue\" to get the rest.",
    "chat.truncated.no_run": ("The code was cut off by the length limit, so I did not offer to run it. Ask for a shorter "
                              "program or write \"continue\"."),
}
