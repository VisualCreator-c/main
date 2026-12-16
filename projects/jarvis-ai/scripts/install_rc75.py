"""Обновление исходного проекта JarvisAI с RC74 до RC75."""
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
  "RC75_REPORT.md": [
    "e394c5a8ffb492d743b471b1807805fd1523cb8c1faefdc028d2037142aa48f4",
    [
      null
    ]
  ],
  "README.md": [
    "0e4ae9a5d26c66e28a8f1ba22b92318c5d0d8238bdf2bbea578283e8c936a45b",
    [
      "f998dd5910bb2425c274a061c32bf3ee4500fa79817430bae3017c033c23f67d"
    ]
  ],
  "src/jarvisai/__init__.py": [
    "527ba3f2260130f63d3f21f86152e28dc3272a9e8b0599c68d6e97837ad254c2",
    [
      "8337d8ee262a3ee9437c3c6052291b0b3ed2e8f03adade7fb16986c28885b625"
    ]
  ],
  "src/jarvisai/settings/schema.py": [
    "fce979844b1238c4462365aa0e760c506992f93a12d4aab78e9527060fbec77c",
    [
      "a2dd3f90543c68d6597155e866fa4dde05cde2baba90ae9f0fda1650c0485a43"
    ]
  ],
  "tests/test_animation.py": [
    "4c64c13e0bfbd50186a86430a899836dd3e3d69819a6fb29754b284c962dcaee",
    [
      "7e681e731763f219a85d0440cfc60f36a6ff0a6b702bd94b9be098c11c75c24a"
    ]
  ],
  "tests/test_settings_ipc.py": [
    "e6c436d7673aba5609c6055c136e7dbed7c897f58cfccc794813f6fef40867cc",
    [
      "a1013bd37305f143914c053741d884a2fcbffec03fc3dc3fe2803cab31556690"
    ]
  ],
  "tests/test_subscription_ui.py": [
    "15191151d7d4249f5607c53dcefe82922aba8aa8bcfe345d8ad964cce291fb2f",
    [
      "54f51ad94ade38d151d606e32983c410a0460a89c6f4dfc1e375214bff6abde8"
    ]
  ],
  "tests/test_ui_smoke.py": [
    "235b9a04db4a04bb8f128beac9c83d3729ca3d6a6ac9378d8e4f0d8ca3efe624",
    [
      "81397d09338c1487f48d4c63325c1a31851ebc8f56850f3f234724efe6e87b4f"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc75-", dir=target.parent)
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

    backup = project / "backups" / f"rc75-{uuid4().hex[:8]}"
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
    print(f"RC75 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
