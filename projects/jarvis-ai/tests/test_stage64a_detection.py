"""Stage 6.4A: language detection tables. Source samples are only ever scanned as text, never run."""
from __future__ import annotations

import unittest

from jarvisai.chat.code_recognition import CodeLanguage as L, DetectionMethod, detect_language
from jarvisai.chat.code_recognition.detectors import UNKNOWN_THRESHOLD
from jarvisai.chat.code_recognition.languages import (alias_to_language, extension_to_language, mentioned_language,
                                                       runtime_for)

SAMPLES: dict[L, list[str]] = {
    L.PYTHON: [
        'print("Hello, Jarvis!")',
        'def add(a, b):\n    return a + b\n',
        'import os\nfor name in os.listdir("."):\n    print(name)',
        'class Dog:\n    def __init__(self, name):\n        self.name = name',
        'x = [i**2 for i in range(10) if i % 2 == 0]\nprint(x)',
        'if __name__ == "__main__":\n    main()',
        'name = input("Имя: ")\nprint(f"Привет, {name}!")',
        'try:\n    risky()\nexcept ValueError as e:\n    print(e)',
        'from collections import Counter\nc = Counter("hello")\nprint(c.most_common(1))',
        'with open("a.txt") as fh:\n    data = fh.read()',
    ],
    L.JAVASCRIPT: [
        'const x = 5;\nconsole.log(x);',
        'function add(a, b) {\n  return a + b;\n}',
        'const add = (a, b) => a + b;\nconsole.log(add(1, 2));',
        'document.getElementById("btn").addEventListener("click", () => alert("hi"));',
        'const fs = require("fs");\nmodule.exports = { read: () => fs.readFileSync("a") };',
        'fetch(url).then(r => r.json()).then(console.log);',
        'let total = 0;\nfor (let i = 0; i < 10; i++) {\n  total += i;\n}\nconsole.log(`Total: ${total}`);',
        'console.log("Привет, мир!");',
    ],
    L.TYPESCRIPT: [
        'interface User {\n  name: string;\n  age: number;\n}\nconst u: User = { name: "A", age: 3 };',
        'type Id = string | number;\nfunction f(x: Id): void { console.log(x); }',
        'export class Foo {\n  private count: number = 0;\n  inc(): number { return ++this.count; }\n}',
    ],
    L.POWERSHELL: [
        'Get-ChildItem -Path C:\\Temp | Where-Object { $_.Length -gt 1MB }',
        'param([string]$Name)\nWrite-Host "Hello $Name"',
        '$files = Get-ChildItem\nforeach ($f in $files) {\n  Write-Output $f.Name\n}',
        'Set-ExecutionPolicy RemoteSigned -Scope CurrentUser',
    ],
    L.BASH: [
        '#!/bin/bash\necho "Hello"\n',
        'for f in *.txt; do\n  echo "$f"\ndone',
        'if [ -f "$1" ]; then\n  cat "$1"\nfi',
        'sudo apt-get update && sudo apt-get install -y git',
        'ls -la | grep ".py" > files.txt 2>&1',
    ],
    L.C: [
        '#include <stdio.h>\nint main(void) {\n    printf("Hello\\n");\n    return 0;\n}',
        '#include <stdlib.h>\nstruct node { int v; struct node *next; };\nint *p = malloc(sizeof(int));',
    ],
    L.CPP: [
        '#include <iostream>\nint main() {\n    std::cout << "Hello" << std::endl;\n}',
        'using namespace std;\nclass A { public: virtual void f() = 0; };',
        'template <typename T>\nT add(T a, T b) { return a + b; }',
        '#include <vector>\nstd::vector<int> v = {1, 2, 3};',
    ],
    L.JAVA: [
        'public class Main {\n    public static void main(String[] args) {\n        System.out.println("Hello");\n    }\n}',
        'import java.util.List;\npublic interface Shape { double area(); }',
        'package com.example;\n\npublic class Foo {\n    @Override\n    public String toString() { return "x"; }\n}',
    ],
    L.HTML: [
        '<!DOCTYPE html>\n<html>\n<head><title>T</title></head>\n<body><p>Hi</p></body>\n</html>',
        '<div class="box">\n  <span id="a">Hello</span>\n</div>',
        '<ul>\n  <li>One</li>\n  <li>Two</li>\n</ul>',
    ],
    L.CSS: [
        'body {\n  margin: 0;\n  color: #333;\n}',
        '.card > .title {\n  font-size: 1.5rem;\n  padding: 4px 8px;\n}',
        '@media (max-width: 600px) {\n  .menu { display: none; }\n}',
    ],
    L.JSON: [
        '{"name": "Jarvis", "version": 6, "tags": ["a", "b"]}',
        '[1, 2, 3]',
        '{\n  "ключ": "значение",\n  "n": null\n}',
    ],
    L.SQL: [
        'SELECT name, age FROM users WHERE age > 18 ORDER BY name;',
        "INSERT INTO users (name) VALUES ('Bob');",
        'CREATE TABLE t (id INTEGER PRIMARY KEY, name VARCHAR(20) NOT NULL);',
        'UPDATE accounts SET balance = balance - 5 WHERE id = 1;',
        'select * from orders',
        'DELETE FROM logs WHERE ts < 100;',
    ],
    L.CSHARP: [
        'using System;\nclass P {\n  static void Main() {\n    Console.WriteLine("Hi");\n  }\n}',
        'public string Name { get; set; }',
    ],
    L.GO: ['package main\n\nimport "fmt"\n\nfunc main() {\n\tfmt.Println("hi")\n}'],
    L.RUST: ['fn main() {\n    let mut x = 5;\n    println!("{}", x);\n}'],
    L.PHP: ['<?php\n$name = "A";\necho $name;\n?>'],
    L.RUBY: ['def greet(name)\n  puts "Hi #{name}"\nend'],
    L.BATCH: ['@echo off\nset NAME=World\necho Hello %NAME%\npause'],
    L.XML: ['<?xml version="1.0"?>\n<root><item id="1">A</item></root>'],
}

UNKNOWN_SAMPLES = [
    "", "   \n  ", "foo bar baz", "lorem ipsum dolor sit amet", "12345", "the quick brown fox",
    "Hello, how are you?", "Привет, как дела?", "@@@ ### !!!", "Please select a file from the list.",
    "Can you help me with my homework tonight?", "Спасибо большое за помощь!",
]


class LanguageSamplesTests(unittest.TestCase):
    def test_every_sample_is_identified(self):
        for lang, samples in SAMPLES.items():
            for src in samples:
                with self.subTest(language=lang.value, source=src[:40]):
                    det = detect_language(src)
                    self.assertIs(det.language, lang, (det.language, det.confidence, det.alternatives))
                    self.assertGreaterEqual(det.confidence, UNKNOWN_THRESHOLD)
                    self.assertIs(det.method, DetectionMethod.CONTENT)
                    self.assertFalse(det.looks_like_prose)

    def test_unknown_samples_are_not_forced_into_a_language(self):
        for src in UNKNOWN_SAMPLES:
            with self.subTest(source=src[:40]):
                det = detect_language(src)
                self.assertIs(det.language, L.UNKNOWN)
                self.assertLess(det.confidence, UNKNOWN_THRESHOLD)

    def test_plain_javascript_is_not_typescript_and_vice_versa(self):
        self.assertIs(detect_language("const a = 1;\nconsole.log(a);").language, L.JAVASCRIPT)
        self.assertIs(detect_language("const a: number = 1;\nconsole.log(a);").language, L.TYPESCRIPT)

    def test_c_versus_cpp(self):
        self.assertIs(detect_language("#include <stdio.h>\nint main(){printf(\"x\");return 0;}").language, L.C)
        self.assertIs(detect_language("#include <iostream>\nint main(){std::cout<<1;}").language, L.CPP)

    def test_json_versus_javascript_object(self):
        self.assertIs(detect_language('{"a": 1}').language, L.JSON)
        self.assertIs(detect_language("const o = {a: 1};").language, L.JAVASCRIPT)

    def test_confidence_is_bounded_for_every_sample(self):
        for samples in SAMPLES.values():
            for src in samples:
                det = detect_language(src)
                self.assertTrue(0.0 <= det.confidence <= 1.0)
                for _lang, alt in det.alternatives:
                    self.assertTrue(0.0 <= alt <= 1.0)

    def test_unicode_identifiers_and_strings_do_not_break_detection(self):
        src = 'def привет(имя):\n    return f"Привет, {имя}! 🚀"\n\nprint(привет("мир"))'
        self.assertIs(detect_language(src).language, L.PYTHON)


class FenceLabelAndExtensionTests(unittest.TestCase):
    LABELS = {
        "python": L.PYTHON, "py": L.PYTHON, "python3": L.PYTHON, "PYTHON": L.PYTHON, "js": L.JAVASCRIPT,
        "node": L.JAVASCRIPT, "javascript": L.JAVASCRIPT, "ts": L.TYPESCRIPT, "typescript": L.TYPESCRIPT,
        "ps1": L.POWERSHELL, "pwsh": L.POWERSHELL, "powershell": L.POWERSHELL, "sh": L.BASH, "shell": L.BASH,
        "zsh": L.BASH, "bash": L.BASH, "bat": L.BATCH, "c": L.C, "cpp": L.CPP, "c++": L.CPP, "cs": L.CSHARP,
        "c#": L.CSHARP, "java": L.JAVA, "go": L.GO, "golang": L.GO, "rs": L.RUST, "rust": L.RUST, "php": L.PHP,
        "rb": L.RUBY, "html": L.HTML, "htm": L.HTML, "css": L.CSS, "json": L.JSON, "jsonc": L.JSON,
        "sql": L.SQL, "postgresql": L.SQL, "xml": L.XML, "yml": L.YAML, "yaml": L.YAML,
    }

    def test_label_aliases(self):
        for label, lang in self.LABELS.items():
            with self.subTest(label=label):
                self.assertEqual(alias_to_language(label), (lang, ""))
                det = detect_language("x", fence_label=label)
                self.assertIs(det.language, lang)
                self.assertIs(det.method, DetectionMethod.FENCE_LABEL)
                self.assertGreaterEqual(det.confidence, 0.9)

    def test_other_languages_by_label_only(self):
        for label in ("lua", "kotlin", "swift", "perl", "dart", "haskell", "scala"):
            with self.subTest(label=label):
                det = detect_language("anything goes here", fence_label=label)
                self.assertIs(det.language, L.OTHER)
                self.assertEqual(det.language_label, label)
        self.assertIsNone(runtime_for(L.OTHER))

    def test_extensions(self):
        table = {"main.py": L.PYTHON, "app.js": L.JAVASCRIPT, "a.ts": L.TYPESCRIPT, "x.ps1": L.POWERSHELL,
                 "run.sh": L.BASH, "m.c": L.C, "m.cpp": L.CPP, "Main.java": L.JAVA, "i.html": L.HTML,
                 "s.css": L.CSS, "d.json": L.JSON, "q.sql": L.SQL, "P.cs": L.CSHARP, "m.go": L.GO,
                 "lib.RS": L.RUST, "w.PHP": L.PHP, "a.rb": L.RUBY, "b.bat": L.BATCH}
        for name, lang in table.items():
            with self.subTest(file=name):
                self.assertEqual(extension_to_language(name)[0], lang)
                det = detect_language("x", filename=name)
                self.assertIs(det.language, lang)
                self.assertIs(det.method, DetectionMethod.FILE_EXTENSION)
        self.assertIsNone(extension_to_language("notes.txt"))
        self.assertEqual(extension_to_language("script.lua"), (L.OTHER, "lua"))

    def test_label_has_priority_over_extension(self):
        det = detect_language("print(1)", fence_label="python", filename="a.js")
        self.assertIs(det.language, L.PYTHON)

    def test_sloppy_label_is_overridden_by_overwhelming_content(self):
        det = detect_language("#include <iostream>\nint main(){ std::cout << 1 << std::endl; }", fence_label="python")
        self.assertIs(det.language, L.CPP)
        self.assertIs(det.method, DetectionMethod.CONTENT_OVERRIDE)
        self.assertTrue(any(e.startswith("label_mismatch") for e in det.evidence))

    def test_label_is_kept_when_content_is_weak(self):
        self.assertIs(detect_language("x = 1", fence_label="javascript").language, L.JAVASCRIPT)

    def test_shebang(self):
        table = {"#!/usr/bin/env python3\nmain()": L.PYTHON, "#!/usr/bin/env node\nrun()": L.JAVASCRIPT,
                 "#!/bin/bash\nls": L.BASH, "#!/usr/bin/env pwsh\nGet-Date": L.POWERSHELL}
        for src, lang in table.items():
            with self.subTest(src=src[:25]):
                self.assertIs(detect_language(src).language, lang)

    def test_output_labels_are_not_languages(self):
        for label in ("text", "output", "log", "traceback", "diff"):
            with self.subTest(label=label):
                det = detect_language("whatever", fence_label=label)
                self.assertIs(det.language, L.UNKNOWN)

    def test_prose_in_a_labelled_fence_is_flagged(self):
        det = detect_language("Hello, how are you?", fence_label="python")
        self.assertTrue(det.looks_like_prose)


class MentionedLanguageTests(unittest.TestCase):
    def test_table(self):
        table = {
            "Fix this JavaScript program": L.JAVASCRIPT, "Explain this Python code": L.PYTHON,
            "объясни этот код на питоне": L.PYTHON, "написать скрипт на PowerShell": L.POWERSHELL,
            "a C++ question": L.CPP, "fix my C# class": L.CSHARP, "TypeScript types": L.TYPESCRIPT,
            "SQL query please": L.SQL, "just chatting": None, "python and javascript both": None,
        }
        for text, lang in table.items():
            with self.subTest(text=text):
                self.assertIs(mentioned_language(text), lang)

    def test_runtime_names_are_requirements_not_availability(self):
        self.assertEqual(runtime_for(L.PYTHON), "python")
        self.assertEqual(runtime_for(L.JAVASCRIPT), "node")
        for lang in (L.HTML, L.CSS, L.JSON, L.UNKNOWN):
            self.assertIsNone(runtime_for(lang))


if __name__ == "__main__":
    unittest.main()
