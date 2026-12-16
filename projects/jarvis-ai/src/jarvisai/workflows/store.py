"""Transactional local storage, shared safely by the UI and Core worker."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path


class WorkflowStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, timeout=5)
        self._db.row_factory = sqlite3.Row
        with self._db:
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS workflows (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, voice_key TEXT NOT NULL UNIQUE,
                    commands TEXT NOT NULL, enabled INTEGER NOT NULL, updated REAL NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'macro'
                );
                CREATE TABLE IF NOT EXISTS preferences (
                    key TEXT PRIMARY KEY, kind TEXT NOT NULL, value TEXT NOT NULL, updated REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS options (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, name TEXT NOT NULL,
                    status TEXT NOT NULL, started REAL NOT NULL, finished REAL,
                    completed INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL, detail TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS run_steps (
                    run_id TEXT NOT NULL, position INTEGER NOT NULL, label TEXT NOT NULL,
                    status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
                    source_line INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (run_id, position)
                );
            """)
            columns = {row["name"] for row in self._db.execute("PRAGMA table_info(workflows)")}
            if "kind" not in columns:
                self._db.execute("ALTER TABLE workflows ADD COLUMN kind TEXT NOT NULL DEFAULT 'macro'")
            step_columns = {row["name"] for row in self._db.execute("PRAGMA table_info(run_steps)")}
            if "source_line" not in step_columns:
                self._db.execute("ALTER TABLE run_steps ADD COLUMN source_line INTEGER NOT NULL DEFAULT 0")
            # No action is resumed automatically after an interrupted process.
            self._db.execute("UPDATE run_steps SET status='interrupted' WHERE status='running'")
            self._db.execute("UPDATE run_steps SET status='skipped' WHERE status='pending'")
            self._db.execute("UPDATE runs SET status='interrupted', finished=? WHERE status='running'", (time.time(),))

    def workflows(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM workflows ORDER BY name COLLATE NOCASE").fetchall()
            return [dict(row, commands=json.loads(row["commands"])) for row in rows]

    def save(self, workflow_id: str, name: str, commands: list[str], enabled: bool, voice_key: str, kind: str = "macro") -> str:
        workflow_id = workflow_id or uuid.uuid4().hex
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO workflows (id,name,voice_key,commands,enabled,updated,kind) VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET "
                "name=excluded.name,voice_key=excluded.voice_key,commands=excluded.commands,"
                "enabled=excluded.enabled,updated=excluded.updated,kind=excluded.kind",
                (workflow_id, name, voice_key, json.dumps(commands, ensure_ascii=False), int(enabled), time.time(), kind))
        return workflow_id

    def delete(self, workflow_id: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM workflows WHERE id=?", (workflow_id,))

    def preferences(self) -> list[dict]:
        with self._lock:
            return [dict(row) for row in self._db.execute("SELECT * FROM preferences ORDER BY key")]

    def remember(self, key: str, kind: str, value: str) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO preferences VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
                             "kind=excluded.kind,value=excluded.value,updated=excluded.updated",
                             (key, kind, value, time.time()))

    def remember_preference(self, key: str, value: str) -> str:
        """Update a user preference atomically with the local memory setting and limit."""
        with self._lock, self._db:
            if not self.memory_enabled():
                return "disabled"
            row = self._db.execute("SELECT kind FROM preferences WHERE key=?", (key,)).fetchone()
            if row is not None and row["kind"] != "text":
                return "full"
            if row is None and self._db.execute("SELECT count(*) FROM preferences").fetchone()[0] >= 200:
                return "full"
            self.remember(key, "text", value)
            return "saved"

    def forget(self, key: str) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM preferences WHERE key=?", (key,))

    def remember_episode(self, key: str, value: str, request_key: str | None = None) -> bool:
        with self._lock, self._db:
            if not self.memory_enabled():
                return False
            current = self._db.execute("SELECT kind FROM preferences WHERE key=?", (key,)).fetchone()
            if current is not None and current["kind"] != "episode":
                return False
            if request_key:
                self._db.execute("DELETE FROM preferences WHERE key=? AND kind='episode'", (request_key,))
            if current is None and self._db.execute("SELECT count(*) FROM preferences").fetchone()[0] >= 200:
                return False
            self._db.execute("INSERT INTO preferences VALUES (?, 'episode', ?, ?) ON CONFLICT(key) DO UPDATE SET "
                             "value=excluded.value,updated=excluded.updated", (key, value, time.time()))
            return True

    def memory_enabled(self) -> bool:
        with self._lock:
            row = self._db.execute("SELECT value FROM options WHERE key='memory_enabled'").fetchone()
            return row is None or row[0] == "1"

    def set_memory_enabled(self, enabled: bool) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO options VALUES ('memory_enabled',?)", ("1" if enabled else "0",))

    def begin(self, workflow: dict, labels: list[str], *, source_lines: list[int] | None = None) -> str:
        lines = source_lines if source_lines is not None else list(range(1, len(labels) + 1))
        run_id = uuid.uuid4().hex
        with self._lock, self._db:
            self._db.execute("INSERT INTO runs (id,workflow_id,name,status,started,total) VALUES (?,?,?,'running',?,?)",
                             (run_id, workflow["id"], workflow["name"], time.time(), len(labels)))
            self._db.executemany(
                "INSERT INTO run_steps (run_id,position,label,source_line,status) VALUES (?,?,?,?,'pending')",
                [(run_id, i, label, line) for i, (label, line) in enumerate(zip(labels, lines, strict=True))])
        return run_id

    def step(self, run_id: str, position: int, status: str, detail: str = "") -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE run_steps SET status=?,detail=? WHERE run_id=? AND position=?",
                             (status, detail[:1000], run_id, position))
            completed = self._db.execute("SELECT COUNT(*) FROM run_steps WHERE run_id=? AND status='success'",
                                         (run_id,)).fetchone()[0]
            self._db.execute("UPDATE runs SET completed=? WHERE id=?", (completed, run_id))

    def finish(self, run_id: str, status: str, detail: str = "") -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE runs SET status=?,detail=?,finished=? WHERE id=?",
                             (status, detail[:1000], time.time(), run_id))
            self._db.execute("UPDATE run_steps SET status=?,detail=? WHERE run_id=? AND status='running'",
                             ("cancelled" if status == "cancelled" else "failed", detail[:1000], run_id))
            self._db.execute("UPDATE run_steps SET status='skipped' WHERE run_id=? AND status='pending'", (run_id,))
            # Bound history. It contains statuses and labels, never tool result bodies.
            stale = self._db.execute("SELECT id FROM runs ORDER BY started DESC LIMIT -1 OFFSET 100").fetchall()
            self._db.executemany("DELETE FROM run_steps WHERE run_id=?", [(row[0],) for row in stale])
            self._db.executemany("DELETE FROM runs WHERE id=?", [(row[0],) for row in stale])

    def clear_history(self) -> None:
        """Clear completed runs and their steps in one transaction."""
        with self._lock, self._db:
            self._db.execute("DELETE FROM run_steps WHERE run_id IN (SELECT id FROM runs WHERE status <> 'running')")
            self._db.execute("DELETE FROM runs WHERE status <> 'running'")

    def history(self) -> list[dict]:
        with self._lock:
            rows = [dict(row) for row in self._db.execute("SELECT * FROM runs ORDER BY started DESC LIMIT 100")]
            by_id = {row["id"]: row for row in rows}
            for row in rows:
                row["steps"] = []
            for step in self._db.execute("SELECT * FROM run_steps ORDER BY run_id,position"):
                owner = by_id.get(step["run_id"])
                if owner is not None:
                    owner["steps"].append(dict(step))
            return rows

    def close(self) -> None:
        with self._lock:
            self._db.close()
