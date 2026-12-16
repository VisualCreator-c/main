"""Локальная история Jarvis Core в SQLite: журнал действий и полная история контекста.

Полная история — отдельная сущность от активного контекста: сжатие контекста её не затрагивает.
Секретное не пишем: текст, который ассистент печатает на клавиатуре или вводит в адресную строку, в журнал не попадает (только длина).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from jarvisai.core.context import ContextEntry
from jarvisai.core.types import PlanStep, Risk, ToolResult

_REDACT = {"keyboard.type": ("text",), "browser.address": ("text",), "ui.set_value": ("text",),
           "browser.page_search": ("query",),
           "files.create_file": ("content",), "system.set_clipboard": ("text",),
           "files.read_file": ("path",), "files.write_file": ("path", "content")}


def redact_args(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    out = dict(args)
    for key in _REDACT.get(tool, ()):
        if key in out:
            out[key] = f"<{len(str(out[key]))} симв.>"
    return out


class HistoryStore:
    def __init__(self, path: str | Path = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self.current_chat_id = 1
        self._lock = threading.Lock()
        with self._lock, self._db:
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS core_actions(id INTEGER PRIMARY KEY, ts REAL, tool TEXT, args TEXT,"
                " risk INTEGER, ok INTEGER, error_code TEXT, message TEXT);"
                "CREATE TABLE IF NOT EXISTS core_entries(id INTEGER PRIMARY KEY, ts REAL, role TEXT, text TEXT,"
                " tokens INTEGER, pinned INTEGER);"
                "CREATE TABLE IF NOT EXISTS chat_messages(id INTEGER PRIMARY KEY, ts REAL, role TEXT, text TEXT);"
                "CREATE TABLE IF NOT EXISTS jarvis_chat_messages(id INTEGER PRIMARY KEY, ts REAL, role TEXT, text TEXT);"
                # Stage 6.4C: execution cards of the AI chat. `anchor_id` = chat_messages.id the card follows.
                "CREATE TABLE IF NOT EXISTS chat_exec_cards(card_id TEXT PRIMARY KEY, anchor_id INTEGER, seq INTEGER,"
                " ts REAL, state TEXT, payload TEXT);")
            self._migrate_chat_kind()

            self._db.execute("CREATE TABLE IF NOT EXISTS chat_threads(id INTEGER PRIMARY KEY, title TEXT NOT NULL)")
            first = self._db.execute("SELECT MIN(id) FROM chat_threads").fetchone()[0]
            if first is None:
                self._db.execute("INSERT INTO chat_threads VALUES(1, '')")
            else:
                self.current_chat_id = first
            for table in ("chat_messages", "chat_exec_cards"):
                columns = {row[1] for row in self._db.execute(f"PRAGMA table_info({table})")}
                if "thread_id" not in columns:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN thread_id INTEGER NOT NULL DEFAULT 1")
                self._db.execute(f"CREATE INDEX IF NOT EXISTS ix_{table}_thread ON {table}(thread_id)")

    def list_chat_threads(self):
        with self._lock:
            return self._db.execute("SELECT id,title FROM chat_threads ORDER BY id").fetchall()

    def create_chat_thread(self, title: str) -> int:
        with self._lock, self._db:
            return int(self._db.execute("INSERT INTO chat_threads(title) VALUES(?)", (title.strip()[:80],)).lastrowid)

    def primary_chat_id(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT MIN(id) FROM chat_threads").fetchone()[0])

    def delete_chat_thread(self, thread_id: int) -> int:
        with self._lock:
            next_chat = self.current_chat_id
            with self._db:
                if next_chat == thread_id:
                    row = self._db.execute("SELECT MIN(id) FROM chat_threads WHERE id<>?", (thread_id,)).fetchone()
                    next_chat = row[0]
                    if next_chat is None:
                        next_chat = self._db.execute("INSERT INTO chat_threads(title) VALUES('')").lastrowid
                self._db.execute("DELETE FROM chat_messages WHERE thread_id=?", (thread_id,))
                self._db.execute("DELETE FROM chat_exec_cards WHERE thread_id=?", (thread_id,))
                self._db.execute("DELETE FROM chat_threads WHERE id=?", (thread_id,))
            self.current_chat_id = next_chat
            return next_chat

    def select_chat_thread(self, thread_id: int) -> None:
        with self._lock:
            if not self._db.execute("SELECT 1 FROM chat_threads WHERE id=?", (thread_id,)).fetchone():
                raise ValueError("Unknown chat")
            self.current_chat_id = thread_id

    def _migrate_chat_kind(self) -> None:
        """Stage 6.4D: ``chat_messages.kind`` отделяет обычные реплики диалога от служебных сообщений интерфейса
        (вопросы подтверждения, статусы запуска, ошибки). Старые базы получают столбец с DEFAULT 'chat':
        прежние строки читаются как раньше, ничего не удаляется и не переписывается."""
        columns = {row[1] for row in self._db.execute("PRAGMA table_info(chat_messages)").fetchall()}
        if "model_id" not in columns:
            self._db.execute("ALTER TABLE chat_messages ADD COLUMN model_id TEXT NOT NULL DEFAULT ''")
        if "metrics" not in columns:
            self._db.execute("ALTER TABLE chat_messages ADD COLUMN metrics TEXT NOT NULL DEFAULT ''")
        if "kind" not in columns:
            self._db.execute("ALTER TABLE chat_messages ADD COLUMN kind TEXT NOT NULL DEFAULT 'chat'")
        if "attachments" not in columns:
            self._db.execute("ALTER TABLE chat_messages ADD COLUMN attachments TEXT NOT NULL DEFAULT '[]'")

    def log_action(self, step: PlanStep, risk: Risk, result: ToolResult) -> None:
        """Подходит как ActionLogger для Executor."""
        args = json.dumps(redact_args(step.tool, dict(step.args)), ensure_ascii=False, default=str)
        with self._lock, self._db:
            self._db.execute("INSERT INTO core_actions(ts,tool,args,risk,ok,error_code,message) VALUES(?,?,?,?,?,?,?)",
                             (time.time(), step.tool, args, int(risk), int(result.ok), result.error_code,
                              result.message[:300]))

    def add_entry(self, e: ContextEntry) -> None:
        """Подходит как history_sink для ContextManager (полная история, не зависит от сжатия)."""
        text = e.text if e.role != "action" else e.text[:500]
        with self._lock, self._db:
            self._db.execute("INSERT INTO core_entries(ts,role,text,tokens,pinned) VALUES(?,?,?,?,?)",
                             (time.time(), e.role, text, e.tokens, int(e.pinned)))

    def recent_actions(self, n: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT ts,tool,args,risk,ok,error_code,message FROM core_actions "
                                    "ORDER BY id DESC LIMIT ?", (n,)).fetchall()
        return [dict(zip(("ts", "tool", "args", "risk", "ok", "error_code", "message"), r)) for r in rows]

    def entry_count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM core_entries").fetchone()[0]

    def conversation_count(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COUNT(*) FROM core_entries WHERE role IN ('user','assistant')").fetchone()[0]


    def add_chat_message(self, role: str, text: str, kind: str = "chat", *, metrics: str = "", model_id: str = "", thread_id: int | None = None,
                         ts: float | None = None, attachments: list[dict] | None = None) -> int:
        """Persist one explicit chat-pane message (separate from the Core action context). Returns its row id.

        ``kind`` is "chat" for ordinary dialogue; any other value ("service", "error") marks a UI-only message
        that must never be sent to the language model after a restart."""
        role = str(role).strip().lower()
        if role not in {"user", "assistant"}:
            raise ValueError("chat role must be user or assistant")
        kind = str(kind or "chat").strip().lower()[:24] or "chat"
        if role == "user":
            kind = "chat"                                  # user text is always real dialogue
        value = str(text)[:100_000]
        with self._lock, self._db:
            owner = self.current_chat_id if thread_id is None else thread_id
            if thread_id is not None and not self._db.execute("SELECT 1 FROM chat_threads WHERE id=?", (owner,)).fetchone():
                raise ValueError("Unknown chat")
            cur = self._db.execute(
                "INSERT INTO chat_messages(ts,role,text,kind,thread_id,metrics,model_id,attachments) VALUES(?,?,?,?,?,?,?,?)",
                (time.time() if ts is None else ts, role, value, kind, owner, metrics, model_id,
                 json.dumps(attachments or [], ensure_ascii=False)))
            return int(cur.lastrowid)

    def recent_chat_messages(self, n: int = 100) -> list[dict[str, Any]]:
        n = max(1, min(int(n), 1000))
        with self._lock:
            rows = self._db.execute("SELECT ts,role,text,id,COALESCE(kind,'chat'),metrics,model_id,attachments FROM chat_messages WHERE thread_id=? "
                                    "ORDER BY id DESC LIMIT ?", (self.current_chat_id, n)).fetchall()
        rows.reverse()
        messages = []
        for row in rows:
            item = dict(zip(("ts", "role", "text", "id", "kind", "metrics", "model_id"), row[:-1]))
            if row[-1] != "[]":
                item["attachments"] = self._attachment_rows(row[-1])
            messages.append(item)
        return messages

    @staticmethod
    def _attachment_rows(raw: str) -> list[dict]:
        try:
            rows = json.loads(raw)
        except (TypeError, ValueError):
            return []
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def chat_file_keys(self, owner: int) -> tuple[str, ...]:
        with self._lock:
            rows = self._db.execute("SELECT attachments FROM chat_messages WHERE thread_id=? AND attachments<>'[]'",
                                    (owner,)).fetchall()
        return tuple(item["key"] for (raw,) in rows for item in self._attachment_rows(raw)
                     if isinstance(item.get("key"), str))

    def chat_message_count(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT COUNT(*) FROM chat_messages WHERE thread_id=?", (self.current_chat_id,)).fetchone()[0])

    def clear_chat_messages(self) -> None:
        """Clear only the local-model conversation (and the execution cards that belong to it)."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM chat_messages WHERE thread_id=?", (self.current_chat_id,))
            self._db.execute("DELETE FROM chat_exec_cards WHERE thread_id=?", (self.current_chat_id,))

    # ---- Stage 6.4C: execution cards -------------------------------------------------------
    def save_exec_card(self, card_id: str, anchor_id: int | None, seq: int, state: str, payload: str) -> None:
        """Insert or update one execution card (payload is JSON built by chat.code_flow.cards)."""
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO chat_exec_cards(card_id,anchor_id,seq,ts,state,payload,thread_id)"
                             " VALUES(?,?,?,?,?,?,?)", (str(card_id), anchor_id, int(seq), time.time(), str(state),
                                                      str(payload), self.current_chat_id))

    def load_exec_cards(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute("SELECT card_id,anchor_id,seq,ts,state,payload FROM chat_exec_cards WHERE thread_id=? "
                                    "ORDER BY COALESCE(anchor_id,0), seq, ts", (self.current_chat_id,)).fetchall()
        return [dict(zip(("card_id", "anchor_id", "seq", "ts", "state", "payload"), row)) for row in rows]

    def exec_card_count(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT COUNT(*) FROM chat_exec_cards WHERE thread_id=?", (self.current_chat_id,)).fetchone()[0])

    def update_exec_card_states(self, mapping: dict[str, str]) -> int:
        """Rewrite `state` (column and payload field) for rows whose state is a key of ``mapping``."""
        changed = 0
        with self._lock, self._db:
            for old, new in mapping.items():
                rows = self._db.execute("SELECT card_id,payload FROM chat_exec_cards WHERE state=? AND thread_id=?", (old, self.current_chat_id)).fetchall()
                for card_id, payload in rows:
                    try:
                        data = json.loads(payload)
                        data["state"] = new
                        payload = json.dumps(data, ensure_ascii=False)
                    except (ValueError, TypeError):
                        pass
                    self._db.execute("UPDATE chat_exec_cards SET state=?, payload=? WHERE card_id=?",
                                     (new, payload, card_id))
                    changed += 1
        return changed

    def add_jarvis_chat_message(self, role: str, text: str) -> None:
        """Persist one message in the separate Jarvis Core command conversation."""
        role = str(role).strip().lower()
        if role not in {"user", "assistant"}:
            raise ValueError("Jarvis chat role must be user or assistant")
        value = str(text)[:100_000]
        with self._lock, self._db:
            self._db.execute("INSERT INTO jarvis_chat_messages(ts,role,text) VALUES(?,?,?)",
                             (time.time(), role, value))

    def recent_jarvis_chat_messages(self, n: int = 100) -> list[dict[str, Any]]:
        n = max(1, min(int(n), 1000))
        with self._lock:
            rows = self._db.execute(
                "SELECT ts,role,text FROM jarvis_chat_messages ORDER BY id DESC LIMIT ?", (n,)
            ).fetchall()
        rows.reverse()
        return [dict(zip(("ts", "role", "text"), row)) for row in rows]

    def jarvis_chat_message_count(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT COUNT(*) FROM jarvis_chat_messages").fetchone()[0])

    def clear_jarvis_chat_messages(self) -> None:
        """Clear only the Jarvis Core command conversation; keep Core context and action log."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM jarvis_chat_messages")

    def clear_actions(self) -> None:
        """Delete the action log independently of conversations."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM core_actions")

    def clear_entries(self) -> None:
        """Delete saved conversation entries while preserving the separate action log."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM core_entries")

    def clear(self) -> None:
        """Delete all conversation history and the separate action log."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM core_actions")
            self._db.execute("DELETE FROM core_entries")
            self.current_chat_id = 1
            self._db.execute("DELETE FROM chat_threads")
            self._db.execute("INSERT INTO chat_threads VALUES(1, '')")
            self._db.execute("DELETE FROM chat_messages")
            self._db.execute("DELETE FROM chat_exec_cards")
            self._db.execute("DELETE FROM jarvis_chat_messages")

    def close(self) -> None:
        with self._lock:
            self._db.close()
