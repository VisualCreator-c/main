"""Stage 6.4C: confirmation parser, card view model, redaction, history persistence. unittest, no Qt."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvisai.chat.code_flow import CardState, ExecutionCard, build_view, parse_reply, redact
from jarvisai.chat.code_flow.confirmation import Reply
from jarvisai.chat.code_flow.view import split_message_segments
from jarvisai.i18n.strings import Translator
from jarvisai.storage.history import HistoryStore


class ParserTests(unittest.TestCase):
    def test_yes_no_cancel(self):
        for text in ("Да", "да.", "Запускай", "Выполняй!", "запусти его", "yes", "Run it"):
            self.assertEqual(parse_reply(text).kind, Reply.YES, text)
        for text in ("Нет", "Не нужно", "не запускай", "no", "Не надо"):
            self.assertEqual(parse_reply(text).kind, Reply.NO, text)
        for text in ("Отмена", "отмени", "cancel", "стоп"):
            self.assertEqual(parse_reply(text).kind, Reply.CANCEL, text)

    def test_only_pure_replies_count(self):
        for text in ("да, расскажи про циклы", "ок", "", "   ", "да\nзапусти", "```python\nда\n```", "запусти все",
                     "Да, но сначала объясни что делает этот код подробно и по шагам", "возможно", "не уверен"):
            self.assertIsNone(parse_reply(text), repr(text))

    def test_selectors(self):
        self.assertEqual(parse_reply("да 2").index, 2)
        self.assertEqual(parse_reply("запусти второй").index, 2)
        self.assertEqual(parse_reply("да, питон").language, "python")
        self.assertEqual(parse_reply("запусти js").language, "javascript")
        self.assertTrue(parse_reply("отмена всех").all_requests)


class ViewTests(unittest.TestCase):
    def t(self, lang="ru"):
        return Translator(lang).t

    def card(self, **kw):
        base = dict(language="python", code="print(1)\nprint(2)", runtime_id="python", runtime_status="available",
                    runtime_version="3.12", validation_ok=True)
        base.update(kw)
        return ExecutionCard(**base)

    def test_success_card(self):
        v = build_view(self.card(state=CardState.SUCCESS, stdout="1\n2\n", exit_code=0, duration_s=0.123), self.t())
        self.assertEqual((v.language_label, v.state_label), ("Python", "Выполнено успешно"))
        self.assertIn("доступна", v.runtime_text)
        self.assertEqual(v.syntax_text, "пройден")
        self.assertEqual(v.stdout, "1\n2\n")
        self.assertIn("Код выхода: 0", v.meta_text)
        self.assertIn("0.12", v.meta_text)
        self.assertEqual(v.tone, "ok")

    def test_every_state_has_a_label_in_both_languages(self):
        for lang in ("ru", "en"):
            for state in CardState:
                v = build_view(self.card(state=state), self.t(lang))
                self.assertFalse(v.state_label.startswith("card.state."), (lang, state))

    def test_syntax_failure_card(self):
        v = build_view(self.card(state=CardState.VALIDATION_FAILED, validation_ok=False, validation_message="oops",
                                 validation_line=3, error_code="invalid_syntax"), self.t())
        self.assertIn("ошибка", v.syntax_text)
        self.assertIn("строка 3", v.syntax_text)
        self.assertTrue(v.note)

    def test_runtime_unavailable_card(self):
        v = build_view(self.card(state=CardState.RUNTIME_UNAVAILABLE, runtime_status="not_installed",
                                 validation_ok=None, error_code="runtime_missing"), self.t())
        self.assertIn("не найдена", v.runtime_text)
        self.assertEqual(v.syntax_text, "не проверялся")

    def test_error_timeout_cancelled_interrupted(self):
        f = build_view(self.card(state=CardState.FAILED, stderr="Boom", exit_code=1), self.t())
        self.assertTrue(f.show_stderr)
        self.assertEqual(f.stderr, "Boom")
        self.assertIn("таймер", build_view(self.card(state=CardState.TIMEOUT), self.t()).note)
        self.assertIn("по вашей команде", build_view(self.card(state=CardState.CANCELLED, cancel_reason="user"), self.t()).note)
        self.assertIn("отказались", build_view(self.card(state=CardState.CANCELLED, cancel_reason="declined"), self.t()).note)
        i = build_view(self.card(state=CardState.INTERRUPTED), self.t())
        self.assertIn("не перезапускается", i.note)
        self.assertEqual(i.state_label, "Прервано (перезапуск приложения)")

    def test_source_label_and_truncation(self):
        v = build_view(self.card(origin="ai_generated", state=CardState.SUCCESS, stdout="x", stdout_truncated=True),
                       self.t())
        self.assertEqual(v.source_label, "Код, написанный Jarvis")
        self.assertTrue(v.truncated_note)

    def test_preview_is_bounded(self):
        v = build_view(self.card(code="\n".join(f"line {i}" for i in range(100))), self.t())
        self.assertEqual(v.code_preview.count("\n"), 13)
        self.assertIn("86", v.code_hidden)

    def test_card_view_model_has_no_action_fields(self):
        names = set(build_view(self.card(), self.t()).__dataclass_fields__)
        self.assertFalse(names & {"run", "execute", "approve", "confirm", "reject", "run_label", "confirm_label"})
        self.assertIn("can_copy", names)               # the only action a card offers is copying the code

    def test_message_segments(self):
        parts = split_message_segments("Вот код:\n```python\nprint(1)\n```\nГотово")
        self.assertEqual([p[0] for p in parts], ["text", "code", "text"])
        self.assertEqual(parts[1][1:], ("python", "print(1)"))
        self.assertEqual(split_message_segments("```python\nprint(1)")[0][0], "text")   # unterminated fence


class RedactionTests(unittest.TestCase):
    def test_secrets_are_removed_from_stored_cards(self):
        with mock.patch.dict(os.environ, {"MY_SECRET_TOKEN": "s3cr3t-value-123456"}):
            card = ExecutionCard(stdout="token=s3cr3t-value-123456\napi_key = abcd1234efgh\nsk-ABCDEFGHIJKLMNOPQRSTUV",
                                 stderr="password: hunter2hunter2")
            payload = card.to_json()
        for leaked in ("s3cr3t-value-123456", "abcd1234efgh", "sk-ABCDEFGHIJKLMNOPQRSTUV", "hunter2hunter2"):
            self.assertNotIn(leaked, payload)
        self.assertIn("[скрыто]", redact("password=abcdefg"))

    def test_environment_is_never_serialised(self):
        with mock.patch.dict(os.environ, {"SOME_API_KEY": "zzzzzzzzzzzz-unique-value"}):
            self.assertNotIn("zzzzzzzzzzzz-unique-value", ExecutionCard(code="print(1)").to_json())

    def test_roundtrip_and_unknown_state(self):
        card = ExecutionCard(language="python", state=CardState.SUCCESS, stdout="ok", exit_code=0)
        again = ExecutionCard.from_json(card.to_json())
        self.assertEqual((again.state, again.stdout, again.exit_code), (CardState.SUCCESS, "ok", 0))
        raw = json.loads(card.to_json())
        raw["state"] = "from_the_future"
        self.assertEqual(ExecutionCard.from_json(json.dumps(raw)).state, CardState.INTERRUPTED)

    def test_output_is_clipped(self):
        data = json.loads(ExecutionCard(stdout="a" * 50_000).to_json())
        self.assertEqual(len(data["stdout"]), 16_000)
        self.assertTrue(data["stdout_truncated"])


class HistoryPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.path = self.dir / "history.db"
        self.h = HistoryStore(self.path)

    def tearDown(self):
        self.h.close()

    def save(self, card):
        self.h.save_exec_card(card.card_id, card.anchor_id, card.seq, card.state.value, card.to_json())

    def test_message_ids_and_card_ordering(self):
        a = self.h.add_chat_message("user", "code")
        b = self.h.add_chat_message("assistant", "answer")
        self.assertNotEqual(a, b)
        rows = self.h.recent_chat_messages()
        self.assertEqual([r["id"] for r in rows], [a, b])
        self.save(ExecutionCard(anchor_id=b, seq=1, state=CardState.SUCCESS))
        self.save(ExecutionCard(anchor_id=a, seq=0, state=CardState.SUCCESS))
        self.save(ExecutionCard(anchor_id=b, seq=0, state=CardState.FAILED))
        self.assertEqual([(c["anchor_id"], c["seq"]) for c in self.h.load_exec_cards()], [(a, 0), (b, 0), (b, 1)])

    def test_results_survive_restart_and_nothing_is_rerun(self):
        card = ExecutionCard(anchor_id=1, state=CardState.SUCCESS, stdout="42\n", exit_code=0)
        self.save(card)
        self.h.close()
        self.h = HistoryStore(self.path)
        loaded = ExecutionCard.from_json(self.h.load_exec_cards()[0]["payload"])
        self.assertEqual((loaded.state, loaded.stdout), (CardState.SUCCESS, "42\n"))

    def test_restart_marks_running_interrupted_and_pending_expired(self):
        for state in (CardState.RUNNING, CardState.AWAITING_CONFIRMATION, CardState.DETECTED, CardState.SUCCESS):
            self.save(ExecutionCard(state=state))
        from jarvisai.chat.code_flow import CodeChatController
        n = CodeChatController(None, store=self.h).recover_after_restart()
        self.assertEqual(n, 3)
        states = sorted(ExecutionCard.from_json(c["payload"]).state.value for c in self.h.load_exec_cards())
        self.assertEqual(states, ["expired", "expired", "interrupted", "success"])
        for c in self.h.load_exec_cards():                      # column and payload agree
            self.assertEqual(c["state"], json.loads(c["payload"])["state"])

    def test_clear_removes_cards(self):
        self.save(ExecutionCard(state=CardState.SUCCESS))
        self.h.add_jarvis_chat_message("user", "keep me")
        self.h.clear_chat_messages()
        self.assertEqual(self.h.exec_card_count(), 0)
        self.assertEqual(self.h.jarvis_chat_message_count(), 1)

    def test_old_database_without_the_table_is_upgraded(self):
        import sqlite3
        old = self.dir / "old.db"
        db = sqlite3.connect(old)
        db.execute("CREATE TABLE chat_messages(id INTEGER PRIMARY KEY, ts REAL, role TEXT, text TEXT)")
        db.execute("INSERT INTO chat_messages(ts,role,text) VALUES(1,'user','hi')")
        db.commit()
        db.close()
        h = HistoryStore(old)
        self.assertEqual(h.recent_chat_messages()[0]["text"], "hi")
        self.assertEqual(h.load_exec_cards(), [])
        h.close()


if __name__ == "__main__":
    unittest.main()
