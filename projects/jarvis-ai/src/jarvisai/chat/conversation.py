"""Stage 6.4D: контекст диалога с локальной моделью. Без Qt.

Правило одно: в модель попадают только реплики ``kind == "chat"``. Служебные сообщения интерфейса (вопросы
подтверждения, статусы запуска, ошибки, пометки об обрыве) показываются и сохраняются, но контекстом не являются —
ни в текущем сеансе, ни после перезапуска приложения.
"""
from __future__ import annotations

from dataclasses import dataclass

from jarvisai.chat.generation import ChatErrorKind, estimate_tokens, sanitize_history

KIND_CHAT = "chat"
KIND_SERVICE = "service"
KIND_ERROR = "error"
MAX_ENTRIES = 400


@dataclass(frozen=True)
class ChatEntry:
    role: str
    text: str
    kind: str = KIND_CHAT


class ConversationLog:
    def __init__(self) -> None:
        self._entries: list[ChatEntry] = []

    def add(self, role: str, text: str, kind: str = KIND_CHAT) -> bool:
        """Запоминает реплику. Возвращает True, если она войдёт в контекст модели."""
        role = "user" if role == "user" else "assistant"
        kind = KIND_CHAT if role == "user" else (kind or KIND_CHAT)
        self._entries.append(ChatEntry(role, str(text)[:100_000], kind))
        del self._entries[:-MAX_ENTRIES]
        return kind == KIND_CHAT

    def load(self, rows: list[dict]) -> None:
        """Восстановление из базы. Строки старых версий без ``kind`` читаются как обычные."""
        self._entries.clear()
        for row in rows:
            role = str(row.get("role", ""))
            if role in {"user", "assistant"}:
                self.add(role, str(row.get("text", "")), str(row.get("kind") or KIND_CHAT))

    def clear(self) -> None:
        self._entries.clear()

    def llm_messages(self, limit: int | None = None) -> list[dict[str, str]]:
        chat = [{"role": e.role, "content": e.text} for e in self._entries if e.kind == KIND_CHAT]
        return sanitize_history(chat if limit is None else chat[-limit:])

    def estimated_tokens(self) -> int:
        return sum(estimate_tokens(e.text) for e in self._entries if e.kind == KIND_CHAT)

    def __len__(self) -> int:
        return sum(1 for e in self._entries if e.kind == KIND_CHAT)


_FAILURE_KEYS = {
    ChatErrorKind.NOT_ALLOWED: "chat.err.not_allowed", ChatErrorKind.NOT_INSTALLED: "chat.err.not_installed",
    ChatErrorKind.NOT_READY: "chat.err.not_ready", ChatErrorKind.TIMEOUT: "chat.err.timeout",
    ChatErrorKind.REQUEST_FAILED: "chat.err.request_failed", ChatErrorKind.INVALID_RESPONSE: "chat.err.invalid_response",
    ChatErrorKind.EMPTY: "chat.err.empty", ChatErrorKind.STOPPED_EMPTY: "chat.err.stopped_empty",
}


def failure_key(kind: object) -> str:
    """i18n-ключ действенного сообщения для вида сбоя (строка или ``ChatErrorKind``)."""
    try:
        return _FAILURE_KEYS.get(ChatErrorKind(kind), "chat.err.other")
    except ValueError:
        return "chat.err.other"
