"""Bounded, text-free diagnostics for dictation -> chat; called on the UI thread."""
from __future__ import annotations
import json
import logging
import math
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)
LIMIT = 20
_FIELDS = {'id', 'started_at', 'model', 'tier', 'stage', 'outcome', 'elapsed_ms',
           'peak_level', 'partial_chars', 'final_chars', 'generation_model', 'generation_tier'}
_STAGES = {'capture', 'recognized', 'capture_failed', 'cancelled', 'submitted', 'routing',
           'generation', 'completed', 'generation_failed', 'not_installed', 'routed_without_llm'}


def _label(value: str) -> str:
    return re.sub(r'[^a-zA-Z0-9_.-]', '_', str(value))[:64]


class DictationDiagnostics:
    def __init__(self, path: Path, *, clock=time.monotonic):
        self.path, self.clock = Path(path), clock
        self.records: list[dict] = []
        self._started: dict[str, float] = {}
        try:
            if self.path.exists() and self.path.stat().st_size <= 128_000:
                rows = json.loads(self.path.read_text(encoding='utf-8')).get('sessions', [])
                if isinstance(rows, list):
                    self.records = [{k: v for k, v in row.items()
                                     if k in _FIELDS and isinstance(v, (str, int, float))}
                                    for row in rows[-LIMIT:] if isinstance(row, dict)
                                    and isinstance(row.get('id'), str) and isinstance(row.get('stage'), str)
                                    and row.get('stage') in _STAGES]
        except (OSError, ValueError, AttributeError):
            log.warning('Could not read dictation diagnostics; starting a new history')

    def begin(self, model: str, tier: str) -> str:
        session = uuid.uuid4().hex
        self.records.append(dict(id=session, started_at=datetime.now(timezone.utc).isoformat(),
                                 model=_label(model), tier=_label(tier), stage='capture', outcome='',
                                 elapsed_ms=0, peak_level=0.0, partial_chars=0, final_chars=0))
        self.records = self.records[-LIMIT:]
        ids = {r.get('id') for r in self.records}
        self._started = {k: v for k, v in self._started.items() if k in ids}
        self._started[session] = self.clock()
        self._save()
        return session

    def progress(self, session: str | None, text: str, level: float) -> None:
        row = self._row(session)
        if row is None or row['stage'] != 'capture':
            return
        row['partial_chars'] = max(row.get('partial_chars', 0), len(text))
        if math.isfinite(level):
            row['peak_level'] = round(max(row.get('peak_level', 0), min(1, max(0, level))), 3)
        # Audio events can arrive each frame: persist only at stage boundaries.

    def finish(self, session: str | None, text: str, reason: str) -> None:
        row = self._row(session)
        if row is None:
            return
        row['final_chars'] = len(text.strip())
        stage = 'recognized' if text.strip() else ('cancelled' if reason == 'cancelled' else 'capture_failed')
        self.mark(session, stage, reason or ('recognized' if text.strip() else 'empty'))

    def generation(self, session: str | None, model: str, tier: str) -> None:
        row = self._row(session)
        if row is not None:
            row['generation_model'], row['generation_tier'] = _label(model), _label(tier)
            self.mark(session, 'generation')

    def mark(self, session: str | None, stage: str, outcome: str = '') -> None:
        if stage not in _STAGES:
            raise ValueError('unknown dictation diagnostic stage')
        row = self._row(session)
        if row is None:
            return
        row['stage'], row['outcome'] = stage, _label(outcome)
        row['elapsed_ms'] = max(0, round((self.clock() - self._started.get(session, self.clock())) * 1000))
        self._save()

    def _row(self, session: str | None) -> dict | None:
        return next((row for row in self.records if session and row.get('id') == session), None)

    def _save(self) -> None:
        temporary = self.path.with_suffix('.tmp')
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps({'schema': 1, 'sessions': self.records}, ensure_ascii=False, indent=2),
                                 encoding='utf-8')
            os.replace(temporary, self.path)
        except OSError as exc:
            log.warning('Could not save dictation diagnostics: %s', type(exc).__name__)
