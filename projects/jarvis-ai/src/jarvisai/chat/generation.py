"""Stage 6.4D: надёжность запроса к локальной модели. Без Qt и без сети — всё проверяется юнит-тестами.

Здесь собраны четыре вещи, которые раньше были размазаны по ``LocalModelManager.chat`` и странице чата:

* классификация сбоев (``ChatErrorKind``) — «модель не готова», «таймаут», «пустая генерация» и т. д.
  больше не сводятся к одному сообщению «пустой ответ»;
* лимиты генерации с учётом модели и размера контекста (раньше было жёсткое ``max_tokens=512``);
* подгонка истории под бюджет контекста (служебные сообщения в историю модели не попадают);
* разбор ответа сервера: ``finish_reason``, блоки ``<think>``, ``reasoning_content``.

Модуль не логирует и не хранит текст сообщений, ключи и переменные окружения.
"""
from __future__ import annotations

import enum
import re
from dataclasses import dataclass


class ChatErrorKind(str, enum.Enum):
    NOT_ALLOWED = "not_allowed"            # модель недоступна на тарифе
    NOT_INSTALLED = "not_installed"        # файл модели не скачан / повреждён
    NOT_READY = "not_ready"                # сервер не стартовал, упал или не успел загрузить модель
    TIMEOUT = "timeout"                    # сервер не ответил за request_timeout
    REQUEST_FAILED = "request_failed"      # сеть/HTTP-ошибка локального сервера
    INVALID_RESPONSE = "invalid_response"  # тело ответа не разобралось (не JSON, нет choices)
    EMPTY = "empty"                        # генерация завершилась штатно, но текста нет
    STOPPED_EMPTY = "stopped_empty"        # остановлена по лимиту/раньше времени и текста нет
    OTHER = "other"


class ChatFinish(str, enum.Enum):
    STOP = "stop"                          # модель сама закончила (EOS / stop-последовательность)
    LENGTH = "length"                      # упёрлись в max_tokens или в контекст
    UNKNOWN = "unknown"                    # сервер не сообщил причину


@dataclass(frozen=True)
class ChatResult:
    """Успешный ответ модели. ``truncated`` = текст получен, но генерация оборвана лимитом."""
    text: str
    finish: ChatFinish = ChatFinish.STOP
    max_tokens: int = 0
    prompt_tokens_est: int = 0
    reasoning_removed: bool = False
    elapsed_seconds: float | None = None
    reasoning_seconds: float | None = None
    tokens_per_second: float | None = None
    rate_is_average: bool = False
    used_tokens: int | None = None
    window_tokens: int | None = None

    @property
    def truncated(self) -> bool:
        return self.finish is ChatFinish.LENGTH


# ---------------------------------------------------------------------------------------- limits
CONTEXT_TOKENS = 4096                      # --ctx-size встроенного сервера (см. LocalModelManager._start_server_locked)
SYSTEM_RESERVE_TOKENS = 64                 # шаблон чата, роли, служебные токены
MIN_OUTPUT_TOKENS = 256
# Потолок ответа зависит от модели: маленькая модель всё равно быстро теряет нить, большая может писать дольше.
MODEL_OUTPUT_CAPS: dict[str, int] = {"jarvis-nano": 1024, "jarvis-lite": 1536, "jarvis-pro": 2048, "jarvis-ultra": 2048}
DEFAULT_OUTPUT_CAP = 1024


def estimate_tokens(text: str) -> int:
    """Грубая оценка без токенизатора. Консервативна для кириллицы (≈2 символа на токен) и кода."""
    if not text:
        return 0
    return max(1, (len(text) + 1) // 2) + 4


@dataclass(frozen=True)
class GenerationLimits:
    max_tokens: int
    history_budget_tokens: int
    context_tokens: int = CONTEXT_TOKENS


def limits_for(model_id: str, *, context_tokens: int = CONTEXT_TOKENS, requested: int | None = None, extended: bool = False) -> GenerationLimits:
    """Лимиты для модели. ``requested`` (например, короткий служебный запрос) может только уменьшить потолок."""
    cap = MODEL_OUTPUT_CAPS.get(str(model_id), DEFAULT_OUTPUT_CAP)
    if extended:
        cap *= 2
    if requested is not None:
        cap = max(16, min(cap, int(requested)))
    cap = min(cap, max(MIN_OUTPUT_TOKENS, context_tokens // 2))
    budget = context_tokens - cap - SYSTEM_RESERVE_TOKENS
    return GenerationLimits(max_tokens=cap, history_budget_tokens=max(128, budget), context_tokens=context_tokens)


def fit_messages(messages: list[dict[str, str]], system_prompt: str, limits: GenerationLimits
                 ) -> tuple[list[dict[str, str]], int]:
    """Оставляет самые свежие сообщения, которые помещаются в бюджет. Возвращает (сообщения, оценка токенов промпта).

    Последнее сообщение пользователя сохраняется всегда (при необходимости обрезается с начала не уместившегося,
    но не подменяется предыдущим): модель обязана ответить именно на него.
    """
    budget = max(64, limits.history_budget_tokens - estimate_tokens(system_prompt))
    kept: list[dict[str, str]] = []
    used = 0
    for message in reversed(messages):
        cost = estimate_tokens(message["content"])
        if kept and used + cost > budget:
            break
        if not kept and cost > budget:              # одно огромное последнее сообщение: режем, а не выбрасываем
            keep_chars = max(200, (budget - 4) * 2)
            message = {"role": message["role"], "content": message["content"][-keep_chars:]}
            cost = estimate_tokens(message["content"])
        kept.append(message)
        used += cost
    kept.reverse()
    while kept and kept[0]["role"] != "user" and len(kept) > 1:
        used -= estimate_tokens(kept[0]["content"])     # диалог должен начинаться с реплики пользователя
        kept.pop(0)
    return kept, used + estimate_tokens(system_prompt) + SYSTEM_RESERVE_TOKENS


# -------------------------------------------------------------------------------------- history
def sanitize_history(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """Приводит историю к виду, который принимает шаблон чата: только user/assistant с текстом, подряд идущие
    реплики одной роли склеиваются (повтор того же текста не дублируется), диалог заканчивается репликой user."""
    out: list[dict[str, str]] = []
    for message in messages:
        role, content = message.get("role"), str(message.get("content", "")).strip()
        if role not in {"user", "assistant"} or not content:
            continue
        if out and out[-1]["role"] == role:
            if out[-1]["content"] != content:
                out[-1] = {"role": role, "content": out[-1]["content"] + "\n\n" + content}
            continue
        out.append({"role": role, "content": content})
    while out and out[-1]["role"] != "user":
        out.pop()                                       # висящая реплика ассистента в конце: отвечать не на что
    return out


# --------------------------------------------------------------------------------------- parsing
_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_THINK_OPEN_TAIL = re.compile(r"<think>.*\Z", re.DOTALL | re.IGNORECASE)


def strip_reasoning(text: str) -> tuple[str, bool]:
    """Убирает блоки рассуждений Qwen3. Незакрытый ``<think>`` (обрыв по лимиту) тоже отбрасывается целиком."""
    cleaned = _THINK_BLOCK.sub("", text)
    cleaned = _THINK_OPEN_TAIL.sub("", cleaned)
    cleaned = cleaned.replace("</think>", "")
    return cleaned.strip(), cleaned.strip() != text.strip()


class InvalidChatResponse(ValueError):
    """Тело ответа не удалось разобрать (не то, что ожидает OpenAI-совместимый /v1/chat/completions)."""


def parse_completion(body: object) -> tuple[str, ChatFinish, bool, bool]:
    """Возвращает (текст, причина остановки, были ли убраны рассуждения, было ли рассуждение вообще).

    Бросает ``InvalidChatResponse`` только если структура ответа неверна. Пустой текст — НЕ ошибка разбора:
    решение (EMPTY / STOPPED_EMPTY) принимает вызывающий, зная причину остановки.
    """
    if not isinstance(body, dict):
        raise InvalidChatResponse("ответ не является объектом JSON")
    if isinstance(body.get("error"), dict):
        message = str(body["error"].get("message", ""))[:200]
        raise InvalidChatResponse(f"сервер сообщил об ошибке: {message}")
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise InvalidChatResponse("в ответе нет choices")
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict):
        raise InvalidChatResponse("в ответе нет message")
    content = message.get("content")
    if content is None:
        content = ""
    if isinstance(content, list):
        content = "".join(str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in content)
    if not isinstance(content, str):
        raise InvalidChatResponse("content имеет неожиданный тип")
    had_reasoning = bool(message.get("reasoning_content"))
    text, removed = strip_reasoning(content)
    reason = str(choice.get("finish_reason") or "").lower()
    finish = ChatFinish.STOP if reason in {"stop", "eos"} else ChatFinish.LENGTH if reason == "length" else ChatFinish.UNKNOWN
    return text, finish, removed or had_reasoning, had_reasoning


def classify_empty(finish: ChatFinish, reasoning_seen: bool) -> ChatErrorKind:
    """Пустой текст после разбора: оборвана ли генерация (часто — модель «думала» до лимита) или она просто пуста."""
    return ChatErrorKind.STOPPED_EMPTY if (finish is ChatFinish.LENGTH or reasoning_seen) else ChatErrorKind.EMPTY
