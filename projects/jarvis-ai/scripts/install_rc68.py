"""Обновление исходного проекта JarvisAI с RC67 до RC68."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4


FILES = json.loads(r'''{
  "RC68_REPORT.md": [
    "eb52e93f3883295dc5edb2939ed53b82bd8b5955549573bff5eb7ef22688f933",
    [
      null
    ]
  ],
  "installer/JarvisAI.spec": [
    "d855595e2350c1142c997f49ced5ccb6662e85f23986dfcac8e27a0d7c1d031e",
    [
      "e8c9601e9a461f92b0d9af436834770d54cc5c87d07d02d8edc87cd047570690"
    ]
  ],
  "scripts/piper_voice_worker.py": [
    "12474747fb7fed3a50156b7278bddac30d8782f7a411c63c29079fc4108a3e82",
    [
      null
    ]
  ],
  "src/jarvisai/__init__.py": [
    "ac4e87fc380b0a25e04d0bad2c019703e8322b00810d08dc7724a8b7e27bf57d",
    [
      "b5b6a71af2f1dde8d1e04adb9dc7d75bb5b36fda060e7244864b18d98b4eceac"
    ]
  ],
  "src/jarvisai/agent/core.py": [
    "c0c3abe437e868edea813a12cf3ea463a67370b126ef0298ec9b0716791265db",
    [
      "9aa41bbd0702a4759b3ce5cd3e04bf25622b6e16c811c7ad937b67e4a933bb8f"
    ]
  ],
  "src/jarvisai/agent/nlu/__init__.py": [
    "823303900a78e0c49dd172f04dc8658399dc0e79fbde146890aa4556f5fc823c",
    [
      "1c8c8b3374a880e7ec7a2e769bb5241e7bc74a45d005201b4a4462ba8aacfc5a"
    ]
  ],
  "src/jarvisai/agent/nlu/browser_phrases.py": [
    "3e9e1e916ca98bfcacec55761d236f13a78df2d77d955fdc01c45633b69f77be",
    [
      "e5056cf11bd85a6411c0f867affa13fa938213ede950a294824a673e3c6ecc5a"
    ]
  ],
  "src/jarvisai/agent/nlu/windowcmd.py": [
    "90da19598f9d0aedaac69ea4aac8593564945c2cb6e3f8a9ea47e491f173d7d7",
    [
      "e50eee3242ec4a00cf1b19f8db74e5f206d386e3021d3bbc6f4d7a857eb849dc"
    ]
  ],
  "src/jarvisai/agent/task_phrases.py": [
    "6c7cd1ea94e3b18560408b0b8f9129b5b51b1a0c943ab2e844054680e74a2610",
    [
      "71e67386a052998e416d03ec7453ced161aee244fa4d98afb427d5fb4d919e68"
    ]
  ],
  "src/jarvisai/chat/code_recognition/analyzer.py": [
    "27681b65d55e160358cfc423715a0dde1bb303b57a65b193b6a81fc325293b5d",
    [
      "9697c3dc795745a47eba93eadcf7aa6703c0b5efdab9d985c111ff48f75a02ca"
    ]
  ],
  "src/jarvisai/chat/code_recognition/extraction.py": [
    "09ddb27962ce7af99ff5537a252ca9d5c127491e5d57a686a3cc58fbbd39f39a",
    [
      "c57d03f0a2031be4ef3836ab2887e8293242376b9dcd0aa3de4c0fe18f092258"
    ]
  ],
  "src/jarvisai/chat/code_recognition/intent.py": [
    "e699200c381a77c4e59e3f0bdabd6ff144eb30c618a038001eb6f537a92aa353",
    [
      "5695bde66488718274228ca5c5d512d6abc8c106a2a7f6bf68fdc21731fb1901"
    ]
  ],
  "src/jarvisai/chat/code_recognition/prose.py": [
    "47a280236e58d5660ae68574f920272b6730e77b32161c1d0dad15ebd88a02c6",
    [
      "ba698ca20eb40780d4cfb5f2f10a291ade031f70631b02bca56ad3d75a07f3bf"
    ]
  ],
  "src/jarvisai/ui/pages/chat_page.py": [
    "b18cd568e2343ca6db5f6171207cd61a7716874e26f1238902adb9c5a49a1f73",
    [
      "726e1504abb9aeb3f12bde39f9615e7761be24baa3e86f93e2fdfde3cf1c44ff"
    ]
  ],
  "src/jarvisai/ui/spelling.py": [
    "fdfad026e2ae4f169bcf928026da000ddc11ad4f92c13006686221dbf856cd0a",
    [
      null
    ]
  ],
  "src/jarvisai/ui/windows_spelling.py": [
    "7bbc89289eb13966e8b09c12989c2e66a96d854a334db95cd758ae597eb73fe2",
    [
      null
    ]
  ],
  "src/jarvisai/voice/controller.py": [
    "f2523bc5672cc8a63131dcc99bbc55b6cebc389a79b2566b185a375c8ee9b9cd",
    [
      "775438da7057210a518c28269fe5d7e81a7fb96a64f1915861f1589d7a9362bf"
    ]
  ],
  "src/jarvisai/voice/pipeline.py": [
    "feae8e78a56f6034c8b1adb6fbcdd25ad4e64eb777d3d4d2b632e97be0f32478",
    [
      "29ce7ab7e0371d4f0d90a41c538634d170008796d74f9e65636791b498930371"
    ]
  ],
  "src/jarvisai/voice/piper_session.py": [
    "0449a306f9a9b3760a697362beb00a7a87440334712e986bcd3efdd7402722f2",
    [
      null
    ]
  ],
  "src/jarvisai/voice/tts.py": [
    "761ad4ead3b94a42c1320ab79ac82e2becf43ba09bab46968a885f2aa9ca6917",
    [
      "e7ce8c4d85a1eb5c0c0bc82d4b354e09f53f5d35e9d1e65311d31f04d4044190"
    ]
  ],
  "src/jarvisai/voice/worker.py": [
    "2f7526410e9737227d2b20f0b1cb195c87f79ecca7d0d65d694418fc699f4f1f",
    [
      "60a0d367ec7e6e3e854ac7759228116fe557c2b5df2467e0fcbefe4b57000fac"
    ]
  ],
  "tests/test_rc68_piper_and_spelling.py": [
    "761f5f84281517695857328ba4340175c03719af02ac8f4f419041b644a2c32b",
    [
      null
    ]
  ],
  "tests/test_site_task.py": [
    "d2fb607b481c0c7588dd2044d8c9618e91cf7434162f65656ee7652bc954121f",
    [
      "c0465c21f6de0b68088250f340a9c3cd6006092f15f5f52b8fdc2846fdebeb8e"
    ]
  ],
  "tests/test_stage64c_flow.py": [
    "5c427959279f611a6fe85bc992e8909265c1226d80b4bcd0266d2a5e094e7f4a",
    [
      "e1131be8b23fbd00225113dbc60633788339f6eea0169b2bf5a3fab7c6da5322"
    ]
  ],
  "tests/test_stage64e_nlu.py": [
    "5e8e8072afa27e2ee6943ad286ad2ab3137f1327752034719bbaa70c2ee2658f",
    [
      "47d569826aaadac2007c13cabca265da684702a84d774905646f57633f59a0f2"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc68-", dir=target.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        shutil.copy2(source, temporary)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def existing_digest(path: Path) -> str | None:
    if path.is_file():
        return sha256(path)
    if path.exists() or path.is_symlink():
        raise ValueError(f"Ожидался файл: {path}")
    return None


def install(bundle: Path, project: Path) -> Path | None:
    targets = []
    for name, (release, previous) in FILES.items():
        source, target = bundle / name, project / name
        if not source.is_file() or sha256(source) != release:
            raise ValueError(f"Повреждён файл обновления: {source}")
        actual = existing_digest(target)
        if actual == release:
            continue
        if actual not in previous:
            raise ValueError(f"Обнаружена другая версия или правка: {target}. Изменения не внесены.")
        targets.append((name, actual))
    if not targets:
        return None

    backup = project / "backups" / f"rc68-{uuid4().hex[:8]}"
    for name, actual in targets:
        if actual is None:
            continue
        saved = backup / name
        saved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(project / name, saved)

    applied = []
    try:
        for name, actual in targets:
            if existing_digest(project / name) != actual:
                raise ValueError(f"Файл изменился во время обновления: {project / name}")
            replace_file(bundle / name, project / name)
            applied.append((name, actual))
            if sha256(project / name) != FILES[name][0]:
                raise ValueError(f"Не совпала контрольная сумма: {project / name}")
    except (OSError, ValueError):
        for name, actual in reversed(applied):
            if actual is None:
                (project / name).unlink()
            else:
                replace_file(backup / name, project / name)
        raise
    return backup


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Папка установленного JarvisAI")
    args = parser.parse_args()
    project = args.project.resolve()
    try:
        backup = install(Path(__file__).resolve().parents[1], project)
    except (OSError, ValueError) as exc:
        print(exc)
        return 1
    print(f"RC68 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
