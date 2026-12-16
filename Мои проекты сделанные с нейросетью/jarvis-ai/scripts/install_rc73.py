"""Обновление исходного проекта JarvisAI с RC72 до RC73."""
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
  "RC73_REPORT.md": [
    "8e084624e268c9edfade813afb7432739b08c8161108ebbe8e34f0e0824c22e6",
    [
      null
    ]
  ],
  "README.md": [
    "54b0543abb2d75d8f8024b6514905129ff9f7af52834241b1fde722831075a9f",
    [
      "d216df74526730fcd4c1bb01ce31ec3b28e777f63be7a457503cc92b94d97ce6"
    ]
  ],
  "installer/JarvisAI.spec": [
    "ae0de49f77cfa4ea4a42d7f3b288c270269084ab1fbabd942cb05ad28cf3b23d",
    [
      "d855595e2350c1142c997f49ced5ccb6662e85f23986dfcac8e27a0d7c1d031e"
    ]
  ],
  "scripts/build_exe.py": [
    "063e022f4d5c9e1201ddee63ea8e2e336ba852aef3b4cd0c3a49ec763766b545",
    [
      "2016268849b462fdc7a2ef77b91cb20780e17767717392f798a03dac98e28c58"
    ]
  ],
  "src/jarvisai/__init__.py": [
    "a9a9d8f596cad67782c2b7dc357f42d096980280681c684efca50115d432a90a",
    [
      "bc07db05b735840ad5fbbdb995fb7ccd9e1d4455ef946a664094295e13cb6af6"
    ]
  ],
  "src/jarvisai/startup.py": [
    "8d7c31ae3cb71b49e22e18838600dff5871ea59f2187acef8e5d16990aa91f02",
    [
      "74b08a8783220f9d1f80421acacf97250f86bb5613f625e5588746b1e2df95fe"
    ]
  ],
  "tests/test_rc66_startup.py": [
    "e1c1f9cfeb70d82986edc46ea0c3875c6e5b1584e78115dc314f4313fc6115d0",
    [
      "75f5e90d1f7886688f0242bb080d6def84bc763abd651614bbfbfe1352becec9"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc73-", dir=target.parent)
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

    backup = project / "backups" / f"rc73-{uuid4().hex[:8]}"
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
    print(f"RC73 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
