"""Stage 6.4A: exact extraction, preservation, multi-block handling. Text only; nothing is run."""
from __future__ import annotations

import unittest

from jarvisai.chat.code_recognition import CodeAnalyzer, CodeLanguage as L, extract
from jarvisai.chat.code_recognition.models import BlockRole


def fence(label: str, body: str, ticks: str = "```") -> str:
    return f"{ticks}{label}\n{body}\n{ticks}"


class FenceExtractionTests(unittest.TestCase):
    def check_invariants(self, text):
        ex = extract(text)
        last = 0
        for b in ex.blocks:
            self.assertEqual(text[b.start:b.end], b.raw)
            self.assertGreaterEqual(b.start, last)
            last = b.end
        return ex

    def test_basic_fence_and_label(self):
        ex = self.check_invariants("Look:\n```python\nprint(1)\n```\nthanks")
        self.assertEqual(len(ex.blocks), 1)
        self.assertEqual(ex.blocks[0].fence_label, "python")
        self.assertEqual(ex.blocks[0].source, "print(1)\n")
        self.assertTrue(ex.blocks[0].terminated)

    def test_tilde_fence_and_long_fence_containing_short_fence(self):
        inner = "```\nnot a block end\n```"
        text = "````markdown\n" + inner + "\n````"
        ex = self.check_invariants(text)
        self.assertEqual(len(ex.blocks), 1)
        self.assertEqual(ex.blocks[0].source, inner + "\n")
        ex2 = self.check_invariants("~~~js\nconsole.log(1)\n~~~")
        self.assertEqual(ex2.blocks[0].fence_label, "js")

    def test_unterminated_fence_is_reported(self):
        ex = self.check_invariants("```python\nprint(1)\nprint(2)")
        self.assertEqual(len(ex.blocks), 1)
        self.assertFalse(ex.blocks[0].terminated)
        self.assertEqual(ex.blocks[0].source, "print(1)\nprint(2)")

    def test_one_line_fence(self):
        ex = self.check_invariants("```python print('x')```")
        self.assertEqual(ex.blocks[0].fence_label, "python")
        self.assertEqual(ex.blocks[0].source, "print('x')")

    def test_empty_fence(self):
        ex = self.check_invariants("```python\n```")
        self.assertEqual(ex.blocks[0].source, "")

    def test_filename_from_info_string_and_preceding_line(self):
        ex = extract('```python title="app.py"\nprint(1)\n```')
        self.assertEqual(ex.blocks[0].filename, "app.py")
        ex = extract("```main.js\nlet a = 1;\n```")
        self.assertEqual((ex.blocks[0].fence_label, ex.blocks[0].filename), ("", "main.js"))
        ex = extract("File: utils.py\n```\ndef f():\n    pass\n```")
        self.assertEqual(ex.blocks[0].filename, "utils.py")
        ex = extract("`index.html`:\n```\n<p>x</p>\n```")
        self.assertEqual(ex.blocks[0].filename, "index.html")

    def test_prose_is_returned_without_code(self):
        ex = extract("Explain:\n```python\nprint(1)\n```\nplease")
        self.assertIn("Explain", ex.prose)
        self.assertIn("please", ex.prose)
        self.assertNotIn("print", ex.prose)


class PreservationTests(unittest.TestCase):
    TRICKY = [
        "def f():\n\tif True:\n\t\treturn 'tab'\n    # mixed indentation\n",
        'print("  leading and trailing spaces   ")   \n',
        "s = 'пример ✓ 🚀 日本語'  # комментарий\n",
        "text = '''multi\n   line\n  string'''\n",
        "x = 1\r\ny = 2\r\n",
        "a = 1\rb = 2\r",
        "mixed = 1\r\nline = 2\nthird = 3\r",
        "\n\n  leading blank lines kept\n\n\n",
        "path = r'C:\\Users\\name\\file.txt'  # backslashes\n",
        "// comment with ``` inside? no: just text\nlet a = 1;\n",
        "tab\tseparated\tvalues\n",
        "zero\u200bwidth and nbsp\u00a0here\n",
    ]

    def test_fenced_source_is_verbatim(self):
        for body in self.TRICKY:
            for ticks in ("```", "~~~"):
                with self.subTest(body=body[:25], ticks=ticks):
                    text = f"{ticks}python\n{body}{ticks}"
                    ex = extract(text)
                    self.assertEqual(len(ex.blocks), 1)
                    self.assertEqual(ex.blocks[0].source, body)
                    self.assertEqual(text[ex.blocks[0].start:ex.blocks[0].end], ex.blocks[0].raw)

    def test_crlf_fences(self):
        text = "Hi\r\n```python\r\nif x:\r\n\tprint(1)\r\n```\r\nbye"
        ex = extract(text)
        self.assertEqual(ex.blocks[0].source, "if x:\r\n\tprint(1)\r\n")
        block = CodeAnalyzer().analyze(text).blocks[0]
        self.assertEqual(block.line_ending, "crlf")
        self.assertEqual(block.source, "if x:\r\n\tprint(1)\r\n")

    def test_line_ending_classification(self):
        a = CodeAnalyzer()
        table = {"```python\nprint(1)\nprint(2)\n```": "lf", "```python\r\nprint(1)\r\n```": "crlf",
                 "```python\nprint(1)\r\nprint(2)\n```": "mixed", "```python print(1)```": "none"}
        for text, ending in table.items():
            with self.subTest(ending=ending):
                self.assertEqual(a.analyze(text).blocks[0].line_ending, ending)

    def test_unfenced_code_keeps_indentation_and_order(self):
        text = "Here is my code:\n\ndef f(x):\n    if x:\n        return 1\n    return 2\n\nprint(f(3))\n\nWhat does it do?"
        ex = extract(text)
        self.assertEqual(len(ex.blocks), 1)
        src = ex.blocks[0].source
        self.assertEqual(src, "def f(x):\n    if x:\n        return 1\n    return 2\n\nprint(f(3))")
        self.assertEqual(text[ex.blocks[0].start:ex.blocks[0].end], src)
        self.assertIn("What does it do?", ex.prose)

    def test_whole_message_code_is_one_block(self):
        text = 'print("Hello, Jarvis!")'
        ex = extract(text)
        self.assertEqual([b.source for b in ex.blocks], [text])

    def test_analysis_does_not_modify_source(self):
        for body in self.TRICKY:
            with self.subTest(body=body[:25]):
                text = f"```python\n{body}```"
                blk = CodeAnalyzer().analyze(text).blocks[0]
                self.assertEqual(blk.source, body)
                self.assertEqual(blk.raw, text)
                self.assertEqual((blk.start, blk.end), (0, len(text)))


class MultiBlockTests(unittest.TestCase):
    def test_blocks_are_separate_in_order_with_own_language(self):
        text = (fence("python", "print('a')") + "\nmiddle text\n" + fence("javascript", "console.log('b');")
                + "\n" + fence("sql", "SELECT 1 FROM t;") + "\n" + fence("json", '{"k": 1}'))
        res = CodeAnalyzer().analyze(text)
        self.assertEqual([b.language for b in res.blocks], [L.PYTHON, L.JAVASCRIPT, L.SQL, L.JSON])
        self.assertEqual([b.index for b in res.blocks], [0, 1, 2, 3])
        self.assertTrue(all(res.blocks[i].end <= res.blocks[i + 1].start for i in range(3)))
        self.assertEqual(res.blocks[0].source, "print('a')\n")
        self.assertEqual(res.languages, (L.PYTHON, L.JAVASCRIPT, L.SQL, L.JSON))

    def test_each_block_detected_independently_without_labels(self):
        text = "First:\n```\ndef f():\n    return 1\n```\nSecond:\n```\nSELECT a FROM b;\n```"
        res = CodeAnalyzer().analyze(text)
        self.assertEqual([b.language for b in res.blocks], [L.PYTHON, L.SQL])

    def test_blocks_are_never_concatenated(self):
        res = CodeAnalyzer().analyze(fence("python", "a = 1") + "\n" + fence("python", "print(a)"))
        self.assertEqual(len(res.blocks), 2)
        for b in res.blocks:
            self.assertNotIn("print(a)" if b.index == 0 else "a = 1\n", b.source)

    def test_output_block_is_not_code(self):
        res = CodeAnalyzer().analyze(fence("python", "print(1)") + "\nOutput:\n" + fence("text", "1"))
        self.assertEqual([b.role for b in res.blocks], [BlockRole.CODE, BlockRole.OUTPUT])
        self.assertEqual(len(res.code_blocks), 1)
        self.assertFalse(res.execution_order_ambiguous)

    def test_traceback_in_unlabelled_fence_is_output(self):
        tb = "Traceback (most recent call last):\n  File \"a.py\", line 1, in <module>\nValueError: x"
        res = CodeAnalyzer().analyze("Fix this error:\n" + fence("", tb) + "\n" + fence("python", "int('x')"))
        self.assertEqual([b.role for b in res.blocks], [BlockRole.OUTPUT, BlockRole.CODE])

    def test_many_blocks_are_capped_not_crashed(self):
        text = "\n".join(fence("python", f"print({i})") for i in range(200))
        res = CodeAnalyzer().analyze(text)
        self.assertLessEqual(len(res.blocks), 64)
        self.assertTrue(res.requires_clarification)


class MixedProseTests(unittest.TestCase):
    def test_code_surrounded_by_russian_prose(self):
        text = "Вот мой код:\n\nfor i in range(3):\n    print(i)\n\nПочему он выводит 0, 1, 2?"
        res = CodeAnalyzer().analyze(text)
        self.assertTrue(res.code_detected)
        self.assertEqual(res.language, L.PYTHON)
        self.assertEqual(res.blocks[0].source, "for i in range(3):\n    print(i)")

    def test_prose_only_has_no_blocks(self):
        for text in ("Hello, how are you today?", "Привет! Расскажи, как работает интернет.",
                     "I want to learn Python. Where should I start?", "Please select a file from the list."):
            with self.subTest(text=text):
                self.assertEqual(extract(text).blocks, ())

    def test_inline_code_span(self):
        ex = extract("What does `len(items)` return?")
        self.assertEqual(len(ex.blocks), 1)
        self.assertTrue(ex.blocks[0].inline)
        res = CodeAnalyzer().analyze("What does `len(items)` return?")
        self.assertFalse(res.blocks[0].is_executable_candidate)

    def test_single_words_in_backticks_are_not_code(self):
        self.assertEqual(extract("Use the `python` command and `pip`.").blocks, ())


if __name__ == "__main__":
    unittest.main()
