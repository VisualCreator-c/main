"""Stage 6.4A: syntax validation interfaces (parse/scan only, never run)."""
from __future__ import annotations

import unittest

from jarvisai.chat.code_recognition import (CodeAnalyzer, CodeLanguage as L, DecisionStatus, ValidationResult,
                                             ValidationStatus as S, ValidatorRegistry, SyntaxValidator, default_registry)

VALID = S.VALID
PLAUSIBLE = S.PLAUSIBLE
INVALID = S.INVALID

TABLE = [
    (L.PYTHON, "print('x')", VALID), (L.PYTHON, "def f(a):\n    return a\n", VALID), (L.PYTHON, "x = 'привет'", VALID),
    (L.PYTHON, "print 'py2'", INVALID), (L.PYTHON, "def f(:\n  pass", INVALID), (L.PYTHON, "if x\n  y", INVALID),
    (L.PYTHON, "Hello, how are you?", INVALID), (L.PYTHON, "  bad indent\nx = 1", INVALID), (L.PYTHON, "a = (1,", INVALID),
    (L.PYTHON, "x = 1\x00", INVALID), (L.PYTHON, ">>> print(1)", INVALID),
    (L.JSON, '{"a": [1, 2, {"b": null}]}', VALID), (L.JSON, "[]", VALID), (L.JSON, "{'a': 1}", INVALID),
    (L.JSON, '{"a": 1,}', INVALID), (L.JSON, '{"a": 1} extra', INVALID), (L.JSON, "// c\n{}", INVALID),
    (L.JAVASCRIPT, 'function f() { return "}"; }', PLAUSIBLE), (L.JAVASCRIPT, "function f() {", INVALID),
    (L.JAVASCRIPT, "var a = [1, 2;", INVALID), (L.JAVASCRIPT, "f())", INVALID), (L.JAVASCRIPT, "var s = `a\nb`;", PLAUSIBLE),
    (L.JAVASCRIPT, "// it's a comment {\nlet a = 1;", PLAUSIBLE), (L.JAVASCRIPT, "/* open\nlet a;", INVALID),
    (L.TYPESCRIPT, "const a: number = (1 + 2);", PLAUSIBLE), (L.TYPESCRIPT, "const a: number = (1 + 2;", INVALID),
    (L.C, "int main() { char c = '}'; return 0; }", PLAUSIBLE), (L.C, "int main() { return 0;", INVALID),
    (L.CPP, "std::vector<int> v{1,2};", PLAUSIBLE), (L.JAVA, 'class A { String s = "x; }', INVALID),
    (L.JAVA, "class A { void f() { } }", PLAUSIBLE), (L.CSHARP, "class A { }}", INVALID),
    (L.RUST, "fn f<'a>(x: &'a str) -> &'a str { x }", PLAUSIBLE), (L.GO, "func main() { x := `raw` }", PLAUSIBLE),
    (L.PHP, "<?php echo 'a'; # note", PLAUSIBLE), (L.CSS, "a { color: red; }", PLAUSIBLE), (L.CSS, "a { color: red;", INVALID),
    (L.SQL, "SELECT 'it''s' FROM t;", PLAUSIBLE), (L.SQL, "SELECT * FROM (SELECT 1;", INVALID),
    (L.SQL, "SELECT 'open FROM t;", INVALID), (L.SQL, "-- it's fine\nSELECT 1;", PLAUSIBLE),
    (L.BASH, 'echo "hi"', PLAUSIBLE), (L.BASH, "echo 'a\\'b", PLAUSIBLE), (L.BASH, "echo 'open", INVALID), (L.BASH, 'echo "open', INVALID),
    (L.BASH, "case $x in a) echo 1;; esac", PLAUSIBLE), (L.BASH, "cat <<EOF\nit's\nEOF", PLAUSIBLE),
    (L.POWERSHELL, 'Write-Host "a"', PLAUSIBLE), (L.POWERSHELL, "Write-Host 'it''s'", PLAUSIBLE),
    (L.POWERSHELL, "if ($a) {", INVALID), (L.POWERSHELL, '$h = @"\nit\'s\n"@', PLAUSIBLE),
    (L.HTML, "<div><p>hi</p></div>", PLAUSIBLE), (L.HTML, "<div><p>hi</div>", PLAUSIBLE), (L.HTML, "just text", INVALID),
    (L.XML, "<a><b/></a>", PLAUSIBLE),
    (L.RUBY, "puts 1", S.NOT_CHECKED), (L.BATCH, "@echo off", S.NOT_CHECKED), (L.YAML, "a: 1", S.NOT_CHECKED),
    (L.UNKNOWN, "anything", S.NOT_CHECKED), (L.OTHER, "anything", S.NOT_CHECKED),
]


class DefaultValidatorTests(unittest.TestCase):
    def test_table(self):
        reg = default_registry()
        for lang, src, expected in TABLE:
            with self.subTest(language=lang.value, source=src[:30]):
                result = reg.validate(lang, src)
                self.assertIsInstance(result, ValidationResult)
                self.assertIs(result.status, expected, result)

    def test_heuristic_validators_never_claim_valid(self):
        reg = default_registry()
        for lang, src, _ in TABLE:
            if lang not in (L.PYTHON, L.JSON):
                self.assertIsNot(reg.validate(lang, src).status, VALID, lang)

    def test_python_error_has_position_and_no_source_text(self):
        r = default_registry().validate(L.PYTHON, "x = 1\nSECRETWORD = (\n")
        self.assertIs(r.status, INVALID)
        self.assertIsNotNone(r.line)
        self.assertNotIn("SECRETWORD", r.message)

    def test_oversized_source_is_not_checked(self):
        r = default_registry().validate(L.PYTHON, "x = 1\n" * 100_000)
        self.assertIs(r.status, S.NOT_CHECKED)

    def test_deeply_nested_python_does_not_crash(self):
        r = default_registry().validate(L.PYTHON, "(" * 5000 + ")" * 5000)
        self.assertIn(r.status, {INVALID, VALID})


class RegistryExtensibilityTests(unittest.TestCase):
    def test_custom_validator_replaces_heuristic_one(self):
        class Strict:
            languages = frozenset({L.JAVASCRIPT})

            def validate(self, source):
                return ValidationResult(S.VALID, "custom", validator="strict-js")

        self.assertIsInstance(Strict(), SyntaxValidator)
        reg = default_registry()
        reg.register(Strict())
        self.assertIs(reg.validate(L.JAVASCRIPT, "x").status, S.VALID)
        analysis = CodeAnalyzer(validators=reg).analyze("```js\nconsole.log(1);\n```")
        self.assertIs(analysis.validation_status, S.VALID)

    def test_faulty_validator_cannot_break_analysis(self):
        class Boom:
            languages = frozenset({L.PYTHON})

            def validate(self, source):
                raise RuntimeError("bug")

        class Garbage:
            languages = frozenset({L.JSON})

            def validate(self, source):
                return "ok"

        reg = ValidatorRegistry([Boom(), Garbage()])
        self.assertIs(reg.validate(L.PYTHON, "x").status, S.NOT_CHECKED)
        self.assertIs(reg.validate(L.JSON, "{}").status, S.NOT_CHECKED)
        r = CodeAnalyzer(validators=reg).analyze("Run this\n```python\nprint(1)\n```")
        self.assertIs(r.validation_status, S.NOT_CHECKED)
        self.assertIsNot(r.execution_decision.status, DecisionStatus.CONFIRMATION_WAIVED)

    def test_empty_registry_checks_nothing(self):
        r = CodeAnalyzer(validators=ValidatorRegistry()).analyze("```python\ndef f(:\n```")
        self.assertIs(r.validation_status, S.NOT_CHECKED)


if __name__ == "__main__":
    unittest.main()
