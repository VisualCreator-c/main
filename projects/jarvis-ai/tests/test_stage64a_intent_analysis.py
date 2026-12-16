"""Stage 6.4A: intent classification and end-to-end analysis. No code is ever executed."""
from __future__ import annotations

import json
import unittest

from jarvisai.chat.code_recognition import (CodeAnalysis, CodeAnalyzer, CodeLanguage as L, DecisionStatus,
                                             ExecutionIntent as E, ExecutionPolicy, SourceOrigin, UserIntent as U,
                                             ValidationStatus as V, classify_intent)
from jarvisai.chat.code_recognition.models import (ClarificationReason as R, CodeBlock, ExecutionDecision,
                                                    NEVER_EXECUTE_INTENTS, ValidationResult)

PY = "```python\nprint(\"Hello, Jarvis!\")\n```"
JS = "```javascript\nconsole.log(1);\n```"

# (message, has_code, expected intent) - classifier level.
INTENT_TABLE = [
    ("Explain this Python code.", True, U.EXPLAIN_CODE), ("What does this code do?", True, U.EXPLAIN_CODE),
    ("Walk me through this function", True, U.EXPLAIN_CODE), ("Why does this print 5?", True, U.EXPLAIN_CODE),
    ("Объясни этот код", True, U.EXPLAIN_CODE), ("Что делает эта программа?", True, U.EXPLAIN_CODE),
    ("Поясни, как работает этот скрипт", True, U.EXPLAIN_CODE),
    ("Review my code", True, U.REVIEW_CODE), ("Can you improve this code?", True, U.REVIEW_CODE),
    ("Is this code good?", True, U.REVIEW_CODE), ("Refactor this function please", True, U.REVIEW_CODE),
    ("Сделай ревью моего кода", True, U.REVIEW_CODE), ("Оптимизируй этот код", True, U.REVIEW_CODE),
    ("Fix this JavaScript program.", True, U.DEBUG_CODE), ("Why does my code crash?", True, U.DEBUG_CODE),
    ("This doesn't work, please debug", True, U.DEBUG_CODE), ("I get an error when I run it", True, U.DEBUG_CODE),
    ("Исправь ошибку в моём коде", True, U.DEBUG_CODE), ("Почини эту программу", True, U.DEBUG_CODE),
    ("Код не работает, помоги", True, U.DEBUG_CODE),
    ("Run this", True, U.EXECUTE_CODE), ("Please execute the code", True, U.EXECUTE_CODE),
    ("Can you run this?", True, U.EXECUTE_CODE), ("Запусти этот код", True, U.EXECUTE_CODE),
    ("Выполни программу", True, U.EXECUTE_CODE),
    ("", True, U.CODE_SUBMITTED), ("Thanks!", True, U.CODE_SUBMITTED),
    ("Here is my program.", True, U.AMBIGUOUS), ("Вот моя программа", True, U.AMBIGUOUS),
    ("Write a calculator in Python", False, U.GENERATE_CODE), ("Create a script that renames files", False, U.GENERATE_CODE),
    ("Напиши функцию на Python", False, U.GENERATE_CODE), ("Сделай калькулятор на C++", False, U.GENERATE_CODE),
    ("Write a calculator in Python and run it.", False, U.GENERATE_AND_EXECUTE),
    ("Write a script and then execute it", False, U.GENERATE_AND_EXECUTE),
    ("Напиши калькулятор на Python и запусти его", False, U.GENERATE_AND_EXECUTE),
    ("Создай программу, которая считает факториал, и выполни её", False, U.GENERATE_AND_EXECUTE),
    ("Hello, how are you?", False, U.ORDINARY_CHAT), ("Привет, как дела?", False, U.ORDINARY_CHAT),
    ("What is recursion?", False, U.ORDINARY_CHAT), ("Что такое рекурсия?", False, U.ORDINARY_CHAT),
    ("Explain how decorators work in Python", False, U.ORDINARY_CHAT),
    ("How do I run a Python script?", False, U.ORDINARY_CHAT), ("Write a poem about spring", False, U.ORDINARY_CHAT),
    ("Write an essay about Python", False, U.ORDINARY_CHAT), ("Запусти браузер", False, U.ORDINARY_CHAT),
    ("Open Notepad", False, U.ORDINARY_CHAT), ("Create a file notes.txt", False, U.ORDINARY_CHAT),
    ("Explain this Python code.", False, U.EXPLAIN_CODE), ("Fix this JavaScript program.", False, U.DEBUG_CODE),
    ("My code doesn't work", False, U.DEBUG_CODE),
]


class IntentTableTests(unittest.TestCase):
    def test_classifier_table(self):
        for text, has_code, expected in INTENT_TABLE:
            with self.subTest(text=text, has_code=has_code):
                self.assertIs(classify_intent(text, has_code=has_code).intent, expected)

    def test_negated_execution_is_never_a_run_request(self):
        table = ["Explain this code but don't run it", "Don't run it, just explain", "Review it without running",
                 "не запускай, просто объясни", "Объясни код, без запуска", "Do not execute this, only review"]
        for text in table:
            with self.subTest(text=text):
                d = classify_intent(text, has_code=True)
                self.assertFalse(d.execution_requested)
                self.assertIn(d.intent, {U.EXPLAIN_CODE, U.REVIEW_CODE})
                self.assertTrue(d.execution_negated)
        d = classify_intent("Write a script but do not run it", has_code=False)
        self.assertIs(d.intent, U.GENERATE_CODE)

    def test_run_request_alongside_debug_is_ignored_not_honoured(self):
        d = classify_intent("Fix and run this", has_code=True)
        self.assertIs(d.intent, U.DEBUG_CODE)
        self.assertTrue(d.execution_ignored)
        self.assertFalse(d.execution_requested)

    def test_informational_run_questions_are_not_commands(self):
        for text in ("How do I run this code?", "Как запустить этот код?"):
            with self.subTest(text=text):
                d = classify_intent(text, has_code=True)
                self.assertFalse(d.execution_requested)
                self.assertIsNot(d.intent, U.EXECUTE_CODE)

    def test_secondary_intents_are_reported(self):
        d = classify_intent("Review and explain my code", has_code=True)
        self.assertIs(d.intent, U.REVIEW_CODE)
        self.assertIn(U.EXPLAIN_CODE, d.secondary)


class SpecExampleTests(unittest.TestCase):
    def setUp(self):
        self.a = CodeAnalyzer()

    def test_hello_jarvis_is_code_submitted_and_only_proposes_execution(self):
        for text in ('print("Hello, Jarvis!")', PY):
            with self.subTest(text=text[:15]):
                r = self.a.analyze(text)
                self.assertTrue(r.code_detected)
                self.assertIs(r.language, L.PYTHON)
                self.assertGreaterEqual(r.language_confidence, 0.65)
                self.assertIs(r.intent, U.CODE_SUBMITTED)
                self.assertIs(r.execution_intent, E.PROPOSED)
                self.assertFalse(r.requires_clarification)
                self.assertIs(r.validation_status, V.VALID)
                self.assertTrue(r.runtime_required)
                self.assertEqual(r.runtime_name, "python")
                self.assertIs(r.origin, SourceOrigin.USER)
                self.assertIs(r.execution_decision.status, DecisionStatus.NEEDS_CONFIRMATION)
                self.assertTrue(r.execution_decision.requires_confirmation)
                self.assertFalse(r.execution_decision.executable_now)

    def test_explain_never_executes(self):
        r = self.a.analyze("Explain this Python code.\n" + PY)
        self.assertIs(r.intent, U.EXPLAIN_CODE)
        self.assertIs(r.execution_intent, E.NONE)
        self.assertIs(r.execution_decision.status, DecisionStatus.BLOCKED)

    def test_explain_without_code_asks_for_the_code(self):
        r = self.a.analyze("Explain this Python code.")
        self.assertIs(r.intent, U.EXPLAIN_CODE)
        self.assertFalse(r.code_detected)
        self.assertTrue(r.requires_clarification)
        self.assertEqual(r.clarification_reasons, (R.NO_CODE_FOUND,))
        self.assertIs(r.mentioned_language, L.PYTHON)
        self.assertIs(r.language, L.UNKNOWN)

    def test_fix_javascript_is_debug_and_never_executes(self):
        for text in ("Fix this JavaScript program.", "Fix this JavaScript program.\n" + JS):
            with self.subTest(text=text[:40]):
                r = self.a.analyze(text)
                self.assertIs(r.intent, U.DEBUG_CODE)
                self.assertIs(r.execution_intent, E.NONE)
                self.assertIsNot(r.execution_decision.status, DecisionStatus.NEEDS_CONFIRMATION)

    def test_generate_and_execute_is_prepared_never_executed(self):
        r = self.a.analyze("Write a calculator in Python and run it.")
        self.assertIs(r.intent, U.GENERATE_AND_EXECUTE)
        self.assertIs(r.execution_intent, E.REQUESTED)
        self.assertIsNotNone(r.generation)
        self.assertIs(r.generation.target_language, L.PYTHON)
        self.assertTrue(r.generation.execute_after)
        self.assertFalse(r.code_detected)
        self.assertIs(r.execution_decision.status, DecisionStatus.NEEDS_CONFIRMATION)
        self.assertFalse(r.execution_decision.executable_now)

    def test_generate_and_execute_without_language_asks_which_language(self):
        r = self.a.analyze("Write a calculator and run it.")
        self.assertIs(r.intent, U.GENERATE_AND_EXECUTE)
        self.assertTrue(r.requires_clarification)
        self.assertIn(R.LANGUAGE_UNKNOWN, r.clarification_reasons)
        self.assertEqual(r.execution_decision.status, DecisionStatus.BLOCKED)

    def test_here_is_my_program_asks_what_to_do(self):
        r = self.a.analyze("Here is my program.\n" + PY)
        self.assertIn(r.intent, {U.AMBIGUOUS, U.CODE_SUBMITTED})
        self.assertTrue(r.requires_clarification)
        self.assertIs(r.execution_intent, E.NONE)
        self.assertIsNot(r.execution_decision.status, DecisionStatus.NEEDS_CONFIRMATION)
        self.assertTrue(r.clarification_question)

    def test_prose_inside_python_fence_is_not_executable_python(self):
        r = self.a.analyze("```python\nHello, how are you?\n```")
        self.assertFalse(r.code_detected)
        self.assertIs(r.validation_status, V.INVALID)
        self.assertTrue(r.blocks[0].looks_like_prose)
        self.assertTrue(r.requires_clarification)
        self.assertIn(R.NOT_CODE, r.clarification_reasons)
        self.assertIs(r.execution_intent, E.NONE)
        self.assertIs(r.execution_decision.status, DecisionStatus.BLOCKED)
        self.assertFalse(r.execution_decision.requires_confirmation)

    def test_run_this_with_prose_in_fence_still_blocked(self):
        r = self.a.analyze("Run this\n```python\nHello, how are you?\n```")
        self.assertIs(r.intent, U.EXECUTE_CODE)
        self.assertEqual(r.execution_decision.status, DecisionStatus.BLOCKED)

    def test_ordinary_conversation(self):
        for text in ("Hello, how are you?", "Привет! Как дела?", "What's the weather like in a desert?", ""):
            with self.subTest(text=text):
                r = self.a.analyze(text)
                self.assertIs(r.intent, U.ORDINARY_CHAT)
                self.assertFalse(r.code_detected)
                self.assertFalse(r.requires_clarification)
                self.assertIs(r.execution_decision.status, DecisionStatus.NOT_APPLICABLE)

    def test_unknown_language_asks_for_clarification(self):
        r = self.a.analyze("```\nfoo := bar @@ baz ## qux\nzap ~> zip\n```")
        self.assertIs(r.language, L.UNKNOWN)
        self.assertTrue(r.requires_clarification)
        self.assertIn(R.LANGUAGE_UNKNOWN, r.clarification_reasons)
        self.assertIs(r.execution_intent, E.NONE)

    def test_russian_and_english_clarification_language(self):
        ru = self.a.analyze("Объясни этот код")
        en = self.a.analyze("Explain this code")
        self.assertEqual((ru.message_language, en.message_language), ("ru", "en"))
        self.assertRegex(ru.clarification_question, r"[А-Яа-я]")
        self.assertNotRegex(en.clarification_question, r"[А-Яа-я]")
        self.assertRegex(ru.reasoning, r"[А-Яа-я]")

    def test_russian_run_request_with_code(self):
        r = self.a.analyze("Запусти этот код:\n```python\nprint('привет')\n```")
        self.assertIs(r.intent, U.EXECUTE_CODE)
        self.assertIs(r.execution_intent, E.REQUESTED)
        self.assertIs(r.execution_decision.status, DecisionStatus.NEEDS_CONFIRMATION)

    def test_unicode_source_roundtrip(self):
        body = 'приветствие = "Привет, мир! 🚀 日本語"\nprint(приветствие)\n'
        r = self.a.analyze(f"```python\n{body}```")
        self.assertEqual(r.blocks[0].source, body)
        self.assertIs(r.validation_status, V.VALID)


class InvalidCodeTests(unittest.TestCase):
    def test_syntax_errors_block_execution_and_ask(self):
        a = CodeAnalyzer()
        table = [("python", "def f(:\n    pass"), ("python", "print('x'"), ("python", "if x\n    y = 1"),
                 ("json", "{'a': 1}"), ("javascript", "function f() {"), ("c", "int main() { return 0;"),
                 ("bash", 'echo "unterminated'), ("sql", "SELECT 'oops FROM t;")]
        for label, body in table:
            with self.subTest(label=label, body=body[:20]):
                r = a.analyze(f"```{label}\n{body}\n```")
                self.assertIs(r.validation_status, V.INVALID)
                self.assertTrue(r.requires_clarification)
                self.assertIn(R.INVALID_CODE, r.clarification_reasons)
                self.assertIs(r.execution_intent, E.NONE)
                self.assertEqual(r.execution_decision.status, DecisionStatus.BLOCKED)
                run = a.analyze(f"Run this\n```{label}\n{body}\n```")
                self.assertIsNot(run.execution_decision.status, DecisionStatus.NEEDS_CONFIRMATION)

    def test_debugging_invalid_code_is_allowed_to_proceed(self):
        r = CodeAnalyzer().analyze("Fix this:\n```python\ndef f(:\n    pass\n```")
        self.assertIs(r.intent, U.DEBUG_CODE)
        self.assertIs(r.validation_status, V.INVALID)
        self.assertFalse(r.requires_clarification)
        self.assertEqual(r.execution_decision.status, DecisionStatus.BLOCKED)

    def test_unclosed_fence_is_invalid(self):
        r = CodeAnalyzer().analyze("```python\nprint(1)")
        self.assertIs(r.validation_status, V.INVALID)
        self.assertEqual(r.execution_decision.status, DecisionStatus.BLOCKED)

    def test_error_message_does_not_echo_source(self):
        secret = "SECRET_TOKEN_12345"
        r = CodeAnalyzer().analyze(f"```python\nx = '{secret}\n```")
        self.assertNotIn(secret, json.dumps(r.to_dict()))
        self.assertNotIn(secret, r.reasoning)
        self.assertNotIn(secret, r.clarification_question or "")


class RecognitionIsNotRuntimeTests(unittest.TestCase):
    def test_recognised_languages_report_requirements_only(self):
        a = CodeAnalyzer()
        table = {"python": ("print(1)", "python"), "javascript": ("console.log(1);", "node"),
                 "java": ("class A {}", "jdk"), "bash": ("echo hi", "bash"), "html": ("<p>x</p>", None),
                 "json": ('{"a": 1}', None), "css": ("a { color: red; }", None), "lua": ("print(1)", None)}
        for label, (body, runtime) in table.items():
            with self.subTest(label=label):
                r = a.analyze(f"```{label}\n{body}\n```")
                self.assertTrue(r.code_detected)
                self.assertEqual(r.runtime_name, runtime)
                self.assertEqual(r.runtime_required, runtime is not None)
                if runtime is None:
                    self.assertIsNot(r.execution_decision.status, DecisionStatus.NEEDS_CONFIRMATION)
                    self.assertIs(r.execution_intent, E.NONE)

    def test_unknown_runtime_free_language_is_still_recognised(self):
        r = CodeAnalyzer().analyze("```lua\nprint('x')\n```")
        self.assertIs(r.language, L.OTHER)
        self.assertEqual(r.blocks[0].language_label, "lua")


class MultiBlockExecutionTests(unittest.TestCase):
    def setUp(self):
        self.a = CodeAnalyzer()

    def test_two_independent_blocks_are_ambiguous(self):
        r = self.a.analyze("Run these\n```python\nprint(1)\n```\n```python\nprint(2)\n```")
        self.assertTrue(r.execution_order_ambiguous)
        self.assertTrue(r.requires_clarification)
        self.assertIn(R.EXECUTION_ORDER_UNCLEAR, r.clarification_reasons)
        self.assertEqual(r.execution_decision.status, DecisionStatus.BLOCKED)
        self.assertIsNone(r.execution_order)

    def test_mixed_language_blocks_are_ambiguous(self):
        r = self.a.analyze("```python\nprint(1)\n```\n```javascript\nconsole.log(2);\n```")
        self.assertTrue(r.execution_order_ambiguous)

    def test_dependency_via_filename_resolves_order(self):
        text = ("File: utils.py\n```python\ndef add(a, b):\n    return a + b\n```\n"
                "File: main.py\n```python\nfrom utils import add\nprint(add(1, 2))\n```")
        r = self.a.analyze(text)
        self.assertEqual([b.filename for b in r.blocks], ["utils.py", "main.py"])
        self.assertEqual(r.blocks[1].dependencies, (0,))
        self.assertEqual(r.blocks[0].dependencies, ())
        self.assertFalse(r.execution_order_ambiguous)
        self.assertEqual(r.execution_order, (0, 1))

    def test_dependency_via_shared_function_name(self):
        text = ("```python\ndef compute_total(items):\n    return sum(items)\n```\n"
                "```python\nprint(compute_total([1, 2]))\n```")
        r = self.a.analyze(text)
        self.assertEqual(r.blocks[1].dependencies, (0,))
        self.assertEqual(r.execution_order, (0, 1))

    def test_html_js_dependency(self):
        text = ('```html\n<button id="b">Go</button>\n```\n'
                '```javascript\ndocument.getElementById("b").addEventListener("click", () => alert(1));\n```')
        r = self.a.analyze(text)
        self.assertEqual(r.blocks[1].dependencies, (0,))

    def test_sql_schema_dependency(self):
        text = ("```sql\nCREATE TABLE users (id INTEGER PRIMARY KEY, name VARCHAR(10));\n```\n"
                "```sql\nSELECT name FROM users;\n```")
        r = self.a.analyze(text)
        self.assertEqual(r.blocks[1].dependencies, (0,))

    def test_dependencies_never_point_to_self_or_out_of_range(self):
        r = self.a.analyze("```python\ndef foo_bar():\n    foo_bar()\n```\n```python\nfoo_bar()\n```")
        for b in r.blocks:
            self.assertNotIn(b.index, b.dependencies)
            self.assertTrue(all(0 <= d < len(r.blocks) for d in b.dependencies))


class AiGeneratedTests(unittest.TestCase):
    def test_ai_output_always_needs_confirmation_even_with_auto_execute(self):
        a = CodeAnalyzer(config=__import__("jarvisai.chat.code_recognition", fromlist=["AnalyzerConfig"]).AnalyzerConfig(
            policy=ExecutionPolicy(auto_execute_user_code=True)))
        request = a.analyze("Write a calculator in Python and run it.")
        r = a.analyze_generated_output("Here:\n```python\nprint(2 + 2)\n```", request=request)
        self.assertIs(r.origin, SourceOrigin.AI_GENERATED)
        self.assertIs(r.intent, U.GENERATE_AND_EXECUTE)
        self.assertIs(r.execution_intent, E.REQUESTED)
        self.assertIs(r.execution_decision.status, DecisionStatus.NEEDS_CONFIRMATION)
        self.assertTrue(r.execution_decision.requires_confirmation)
        self.assertFalse(r.execution_decision.executable_now)

    def test_ai_output_without_run_request_is_not_runnable(self):
        r = CodeAnalyzer().analyze_generated_output("```python\nprint(1)\n```")
        self.assertIs(r.intent, U.GENERATE_CODE)
        self.assertIs(r.origin, SourceOrigin.AI_GENERATED)
        self.assertEqual(r.execution_decision.status, DecisionStatus.BLOCKED)

    def test_ai_invalid_code_is_blocked_and_flagged(self):
        a = CodeAnalyzer()
        req = a.analyze("Write a script in Python and run it")
        r = a.analyze_generated_output("```python\ndef broken(:\n```", request=req)
        self.assertIs(r.validation_status, V.INVALID)
        self.assertEqual(r.execution_decision.status, DecisionStatus.BLOCKED)
        self.assertTrue(r.requires_clarification)


class PolicyTests(unittest.TestCase):
    def blocks(self, text):
        return CodeAnalyzer().analyze(text).blocks

    def evaluate(self, policy, intent, origin=SourceOrigin.USER, text=PY, clar=False, order=False):
        return policy.evaluate(intent=intent, origin=origin, blocks=self.blocks(text), requires_clarification=clar,
                               execution_order_ambiguous=order)

    def test_default_is_no_auto_execution(self):
        self.assertFalse(ExecutionPolicy().auto_execute_user_code)

    def test_user_code_requires_confirmation_by_default(self):
        d = self.evaluate(ExecutionPolicy(), U.CODE_SUBMITTED)
        self.assertEqual((d.status, d.requires_confirmation), (DecisionStatus.NEEDS_CONFIRMATION, True))

    def test_opt_in_waives_confirmation_for_user_code_only(self):
        p = ExecutionPolicy(auto_execute_user_code=True)
        user = self.evaluate(p, U.EXECUTE_CODE)
        self.assertEqual(user.status, DecisionStatus.CONFIRMATION_WAIVED)
        self.assertFalse(user.executable_now)
        ai = self.evaluate(p, U.EXECUTE_CODE, origin=SourceOrigin.AI_GENERATED)
        self.assertEqual((ai.status, ai.requires_confirmation), (DecisionStatus.NEEDS_CONFIRMATION, True))

    def test_never_execute_intents_are_blocked_even_with_opt_in(self):
        p = ExecutionPolicy(auto_execute_user_code=True)
        for intent in NEVER_EXECUTE_INTENTS:
            for origin in SourceOrigin:
                with self.subTest(intent=intent.value, origin=origin.value):
                    d = self.evaluate(p, intent, origin)
                    self.assertIn(d.status, {DecisionStatus.BLOCKED, DecisionStatus.NOT_APPLICABLE})
                    self.assertFalse(d.executable_now)

    def test_clarification_invalid_and_order_block_even_with_opt_in(self):
        p = ExecutionPolicy(auto_execute_user_code=True)
        self.assertEqual(self.evaluate(p, U.EXECUTE_CODE, clar=True).status, DecisionStatus.BLOCKED)
        self.assertEqual(self.evaluate(p, U.EXECUTE_CODE, order=True).status, DecisionStatus.BLOCKED)
        self.assertEqual(self.evaluate(p, U.EXECUTE_CODE, text="```python\ndef f(:\n```").status, DecisionStatus.BLOCKED)
        self.assertEqual(self.evaluate(p, U.EXECUTE_CODE, text="```python\nHello, how are you?\n```").status,
                         DecisionStatus.BLOCKED)

    def test_executable_now_cannot_be_true(self):
        with self.assertRaises(ValueError):
            ExecutionDecision(DecisionStatus.NEEDS_CONFIRMATION, True, "x", executable_now=True)


class ModelValidationTests(unittest.TestCase):
    def good(self, **over):
        base = dict(code_detected=False, language=L.UNKNOWN, language_confidence=0.0, blocks=(), intent=U.ORDINARY_CHAT,
                    intent_confidence=0.5, execution_intent=E.NONE, requires_clarification=False,
                    validation_status=V.NOT_CHECKED, runtime_required=False, origin=SourceOrigin.USER, reasoning="r",
                    execution_decision=ExecutionDecision(DecisionStatus.NOT_APPLICABLE, False, "n"))
        base.update(over)
        return CodeAnalysis(**base)

    def test_valid_construction(self):
        self.assertEqual(self.good().schema_version, 1)

    def test_invalid_constructions_raise(self):
        bad = [dict(language_confidence=1.5), dict(intent_confidence=-0.1), dict(llm_status="maybe"),
               dict(message_language="fr"), dict(requires_clarification=True),
               dict(clarification_question="why?"), dict(intent=U.EXPLAIN_CODE, execution_intent=E.PROPOSED),
               dict(intent=U.EXECUTE_CODE, execution_intent=E.NONE), dict(intent=U.AMBIGUOUS, execution_intent=E.REQUESTED),
               dict(intent=U.GENERATE_AND_EXECUTE, execution_intent=E.REQUESTED),
               dict(origin=SourceOrigin.AI_GENERATED, execution_decision=ExecutionDecision(
                   DecisionStatus.CONFIRMATION_WAIVED, False, "x"))]
        for over in bad:
            with self.subTest(over=list(over)):
                with self.assertRaises(ValueError):
                    self.good(**over)

    def test_block_validation(self):
        kw = dict(index=0, source="x", raw="x", start=0, end=1, language=L.PYTHON, language_confidence=0.5,
                  detection_method=__import__("jarvisai.chat.code_recognition", fromlist=["DetectionMethod"]).DetectionMethod.CONTENT)
        CodeBlock(**kw)
        for over in (dict(language_confidence=2), dict(end=-1), dict(line_ending="weird"), dict(dependencies=(0,))):
            with self.subTest(over=over):
                with self.assertRaises(ValueError):
                    CodeBlock(**{**kw, **over})
        with self.assertRaises(ValueError):
            ValidationResult("valid")  # type: ignore[arg-type]

    def test_to_dict_is_json_serialisable_and_hides_source_by_default(self):
        r = CodeAnalyzer().analyze("Explain:\n```python\nprint('hidden-source')\n```")
        text = json.dumps(r.to_dict())
        self.assertNotIn("hidden-source", text)
        self.assertIn("hidden-source", json.dumps(r.to_dict(include_source=True)))
        self.assertEqual(json.loads(text)["intent"], "explain_code")


if __name__ == "__main__":
    unittest.main()
