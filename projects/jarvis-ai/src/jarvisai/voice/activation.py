"""Stage 6.4F — голосовая активация: разбор «Джарвис, <команда>» и явная машина состояний.

Модуль чистый: без Qt, потоков, микрофона и TTS; время подаётся извне (`clock`), поэтому всё проверяется
детерминированно. Он ничего не знает об инструментах Windows: на выходе — только решение
(`Decision`: dispatch / ack / ignore) и очищенный текст команды, который контроллер передаёт в существующую
точку входа Jarvis Core (`VoiceController.submit_text` → `CoreRunner` → `JarvisCore.handle`).

Состояния (одна активация = от wake-word до конца обработки команды):

    IDLE ── wake ──► WAKE_DETECTED ── capture_started ──► LISTENING_FOR_COMMAND
    LISTENING_FOR_COMMAND ── final(команда) ──► PROCESSING ── reply_done ──► COOLDOWN ──(время)──► IDLE
    LISTENING_FOR_COMMAND ── wake_idle / пустой final ──► SPEAKING_ACK ── ack_finished ──► LISTENING_FOR_COMMAND
    любое ── reset (ошибка, остановка, тайм-аут) ──► IDLE

Гарантии:
* ровно одно подтверждение на активацию (`_ack_sent`), и не чаще `ack_min_interval`;
* подтверждение подавляется, как только в потоке появилась речь команды (`command_activity`) или пришла
  команда в том же final;
* команда после «Джарвис» извлекается без потерь (`parse_wake_utterance`), а пустая команда не отправляется;
* одинаковая команда в течение `dup_window` секунд выполняется один раз (дубли partial/final);
* зависшие состояния снимаются `tick()` (watchdog), `reset()` вызывается при любой ошибке.
"""
from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from jarvisai.voice import wake as wakemod

# Подтверждение одиночного «Джарвис» — фиксированный короткий текст без LLM (ТЗ 6.4F §6).
WAKE_ACK_TEXT: dict[str, str] = {"ru": "Я здесь, слушаю вас.", "en": "I'm here, listening."}   # запасной вариант

_EDGE_PUNCT = " \t\r\n,.;:!?-–—…«»\"'"
_TOKEN = re.compile(r"\S+")


class ActivationState(str, Enum):
    IDLE = "idle"                                  # ждём wake-word
    WAKE_DETECTED = "wake_detected"                # wake получен, захват команды ещё не подтверждён
    LISTENING_FOR_COMMAND = "listening_for_command"
    SPEAKING_ACK = "speaking_ack"
    PROCESSING = "processing"
    COOLDOWN = "cooldown"                          # короткая пауза после команды


# --------------------------------------------------------------------------- разбор текста
@dataclass(frozen=True)
class WakeUtterance:
    has_wake: bool
    command: str                                   # исходный текст после wake-word (регистр и слова сохранены)
    wake_word: str = ""
    lang: str = ""                                 # "ru" | "en" по варианту wake-word, если он был


def parse_wake_utterance(text: str) -> WakeUtterance:
    """Отделяет ведущее «(эй,) Джарвис(, Джарвис…)» от команды, не трогая остальной текст.

    * Распознаются только канонические варианты из `wake.WAKE_VARIANTS` (RU и EN) и заикание
      «дж-джарвис» / «дж джарвис». Слабые фонетические алиасы здесь намеренно не используются:
      wake-событие уже подтверждено конвейером, а в тексте не должны исчезать обычные слова.
    * Слова, лишь похожие на wake-word («джарвисом»), не удаляются.
    * Повторные «Джарвис, Джарвис, открой…» схлопываются; пустая команда остаётся пустой.
    * Филлеры («эй», «hey») снимаются только если за ними действительно идёт wake-word.
    """
    source = str(text or "")
    tokens = [(m.start(), m.end(), wakemod.normalize_token(m.group())) for m in _TOKEN.finditer(source)]
    i, n = 0, len(tokens)
    fillers = 0
    while i < n and tokens[i][2] in wakemod.FILLERS and fillers < 2:
        i, fillers = i + 1, fillers + 1
    wake_word, lang, consumed_to = "", "", None
    while i < n:
        token = tokens[i][2]
        following = tokens[i + 1][2] if i + 1 < n else ""
        if token in wakemod.all_variants():
            wake_word, lang = token, lang or wakemod.variant_language(token)
            consumed_to = tokens[i][1]
            i += 1
        elif following and wakemod._is_stutter_prefix(token, following):
            i += 1                                  # «дж» перед «джарвис» — часть имени
        elif not token and consumed_to is not None:
            consumed_to = tokens[i][1]              # «...» между повторами wake-word
            i += 1
        else:
            break
    if consumed_to is None:
        return WakeUtterance(False, source.strip(), "", "")
    return WakeUtterance(True, source[consumed_to:].lstrip(_EDGE_PUNCT).strip(), wake_word, lang)


def normalize_command(text: str) -> str:
    """Ключ для сравнения дублей: регистр, «ё», пунктуация и пробелы не важны."""
    value = re.sub(r"[^\w\s]", " ", str(text).casefold().replace("ё", "е"))
    return " ".join(value.split())


# --------------------------------------------------------------------------- решения
@dataclass(frozen=True)
class Decision:
    action: str                                     # "dispatch" | "ack" | "queue" | "ignore"
    command: str = ""
    reason: str = ""
    lang: str = ""


class ActivationMachine:
    """Детерминированная машина одной голосовой активации. Все методы вызываются из одного потока (UI)."""

    def __init__(self, clock: Callable[[], float], *, cooldown: float = 1.5, ack_min_interval: float = 4.0,
                 dup_window: float = 2.0, listen_timeout: float = 20.0, ack_timeout: float = 10.0) -> None:
        self._clock = clock
        self.cooldown, self.ack_min_interval = cooldown, ack_min_interval
        self.dup_window, self.listen_timeout, self.ack_timeout = dup_window, listen_timeout, ack_timeout
        self._state = ActivationState.IDLE
        self._deadline: float | None = None
        self._ack_armed = False        # подтверждение допустимо (активация началась с wake-word)
        self._ack_sent = False
        self._last_ack_at = -1e9
        self._last_norm, self._last_dispatch_at = "", -1e9
        self.lang = ""
        self._queued: str = ""         # команда, услышанная вместе с wake/во время подтверждения: выполняется после него
        self.history: deque[tuple[str, str, str]] = deque(maxlen=64)   # (из, в, причина) — для диагностики и тестов

    # ------------------------------------------------------------ состояние
    @property
    def state(self) -> ActivationState:
        if self._state is ActivationState.COOLDOWN and self._clock() >= (self._deadline or 0.0):
            self._go(ActivationState.IDLE, "cooldown_elapsed")
        return self._state

    @property
    def ack_pending(self) -> bool:
        """Подтверждение ещё возможно: wake был, команды в потоке нет, подтверждение не звучало."""
        return (self._ack_armed and not self._ack_sent
                and self.state in (ActivationState.WAKE_DETECTED, ActivationState.LISTENING_FOR_COMMAND))

    def _go(self, new: ActivationState, reason: str, deadline: float | None = None) -> None:
        if new is not self._state:
            self.history.append((self._state.value, new.value, reason))
        self._state = new
        self._deadline = deadline

    # ------------------------------------------------------------ события
    def wake(self, lang: str | None = None) -> bool:
        """Wake-word подтверждён конвейером. False — активация игнорируется (команда/ack уже идут)."""
        state, now = self.state, self._clock()
        if state in (ActivationState.PROCESSING, ActivationState.SPEAKING_ACK):
            return False
        repeated = state in (ActivationState.WAKE_DETECTED, ActivationState.LISTENING_FOR_COMMAND)
        if lang in ("ru", "en"):
            self.lang = lang
        if not repeated:
            self._ack_sent = False
        # Повторный wake внутри той же активации или сразу после подтверждения не даёт нового подтверждения.
        self._ack_armed = (not self._ack_sent) and (now - self._last_ack_at >= self.ack_min_interval)
        self._go(ActivationState.WAKE_DETECTED, "wake", now + self.listen_timeout)
        return True

    def capture_started(self, from_wake: bool = False) -> None:
        """Воркер открыл окно команды (voice.state=listening). Без wake-word (кнопка) подтверждения нет."""
        state, now = self.state, self._clock()
        if state in (ActivationState.PROCESSING, ActivationState.SPEAKING_ACK):
            return
        if state in (ActivationState.IDLE, ActivationState.COOLDOWN):
            self._ack_armed, self._ack_sent = False, False
        self._go(ActivationState.LISTENING_FOR_COMMAND, "capture_started", now + self.listen_timeout)

    def command_activity(self) -> None:
        """В потоке команды появилась речь (partial): подтверждение «поверх команды» запрещено."""
        self._ack_armed = False

    def wake_idle(self) -> Decision:
        """Конвейер: после wake-word тишина дольше окна команды → это одиночное «Джарвис»."""
        if self.ack_pending:
            return self._start_ack()
        return Decision("ignore", reason="ack_not_pending")

    def final(self, text: str) -> Decision:
        """Итоговый транскрипт. Возвращает, что делать: отправить команду, подтвердить wake или игнорировать."""
        state, now = self.state, self._clock()
        parsed = parse_wake_utterance(text)
        if parsed.lang:
            self.lang = parsed.lang
        command = parsed.command if parsed.has_wake else str(text).strip()
        if not command:
            if parsed.has_wake:
                if self.ack_pending or (state in (ActivationState.IDLE, ActivationState.COOLDOWN)
                                        and now - self._last_ack_at >= self.ack_min_interval):
                    return self._start_ack()
                return Decision("ignore", reason="wake_only_already_active")
            return Decision("ignore", reason="empty")
        if state is ActivationState.PROCESSING:
            return Decision("ignore", reason="busy")
        norm = normalize_command(command)
        if not norm:
            return Decision("ignore", reason="empty")
        if state is ActivationState.SPEAKING_ACK:
            # Команда пришла, пока готовится/звучит подтверждение: не теряем её и не выполняем поверх ack —
            # она будет выдана `release_queued()` после настоящего завершения озвучивания.
            if norm == normalize_command(self._queued):
                return Decision("ignore", reason="duplicate")
            self._queued = command
            self._ack_armed = False
            return Decision("queue", command=command, lang=parsed.lang or self.lang)
        if norm == self._last_norm and now - self._last_dispatch_at < self.dup_window:
            self._go(ActivationState.COOLDOWN, "duplicate", now + self.cooldown)
            return Decision("ignore", reason="duplicate")
        self._last_norm, self._last_dispatch_at = norm, now
        self._ack_armed = False
        self._go(ActivationState.PROCESSING, "dispatch")
        return Decision("dispatch", command=command, lang=parsed.lang or self.lang)

    def final_empty(self, reason: str) -> Decision:
        """Окно команды закончилось без текста (тишина или нераспознанная речь)."""
        if self.ack_pending and reason in ("empty", "no_speech"):
            return self._start_ack()
        if self.state not in (ActivationState.PROCESSING, ActivationState.SPEAKING_ACK):
            self.reset(f"final_empty:{reason}")
        return Decision("ignore", reason="no_command")

    def _start_ack(self) -> Decision:
        now = self._clock()
        self._ack_sent, self._ack_armed, self._last_ack_at = True, False, now
        self._go(ActivationState.SPEAKING_ACK, "ack", now + self.ack_timeout)
        return Decision("ack", lang=self.lang if self.lang in WAKE_ACK_TEXT else "")

    def ack_finished(self, ok: bool = True) -> None:
        """Подтверждение отзвучало (или не удалось): снова слушаем команду без повторного wake-word."""
        if self._state is ActivationState.SPEAKING_ACK:
            self._go(ActivationState.LISTENING_FOR_COMMAND, "ack_done" if ok else "ack_failed",
                     self._clock() + self.listen_timeout)

    @property
    def has_queued(self) -> bool:
        return bool(self._queued)

    def release_queued(self) -> Decision:
        """После ack: отложенная команда → dispatch (повторный wake не нужен). Пусто → ignore."""
        command, self._queued = self._queued, ""
        norm = normalize_command(command)
        if not norm:
            return Decision("ignore", reason="no_queued")
        now = self._clock()
        self._last_norm, self._last_dispatch_at = norm, now      # дубль той же фразы в новом окне не пройдёт
        self._ack_armed = False
        self._go(ActivationState.PROCESSING, "dispatch_queued")
        return Decision("dispatch", command=command, lang=self.lang)

    def reply_done(self) -> None:
        if self._state is ActivationState.PROCESSING:
            self._go(ActivationState.COOLDOWN, "reply_done", self._clock() + self.cooldown)

    def reset(self, reason: str = "reset") -> None:
        """Безусловный возврат в IDLE: ошибка, остановка, выключение, тайм-аут."""
        self._ack_armed = self._ack_sent = False
        self._queued = ""
        self._go(ActivationState.IDLE, reason)

    def tick(self) -> str:
        """Watchdog: снимает зависшие LISTENING/SPEAKING_ACK. Возвращает "ack_expired" | "listen_expired" | ""."""
        now = self._clock()
        if self._deadline is None or now < self._deadline:
            return ""
        if self._state is ActivationState.SPEAKING_ACK:
            self.ack_finished(ok=False)
            return "ack_expired"
        if self._state in (ActivationState.WAKE_DETECTED, ActivationState.LISTENING_FOR_COMMAND):
            self.reset("listen_timeout")
            return "listen_expired"
        return ""
