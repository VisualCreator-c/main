"""Обновление исходного проекта JarvisAI с RC70 до RC71."""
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
  "JarvisAI_RC71_Tester_Guide.md": [
    "73d51b9b9ac6f6bb8eeb016652c3e1f3eb923c4e2e7de353032936068862dbf4",
    [
      null
    ]
  ],
  "RC71_REPORT.md": [
    "b35ff8fa88eb4a233b974441a6cef42333cb81535c298040914027d92109bf1f",
    [
      null
    ]
  ],
  "README.md": [
    "177c602f78d315a2305b66e3abeb4fa3bf71b1a76a70ae6067375f8f30d4c6f9",
    [
      "ab9509e9cfe5cbeb2d6a0e76a9b740d205f13e93d4dbfef65322032773d2057b"
    ]
  ],
  "docs/ALPHA_6_7C.md": [
    "9ab2f4c1280c7a0317f35143ff588fa01b8b7d89c314ae9cefaef8a8e3a4ce63",
    [
      "4999935d23f0c591f4eaaa78299cb7afc06c44d545b3cb7588fad34f770c4d29"
    ]
  ],
  "src/jarvisai/__init__.py": [
    "61fbfebcf1c37f34f241b03d0365cfe4b9cf8b6bdec81a896079f0be1f6b441e",
    [
      "e2073282255beac5d48e56bf7cd481df11145fe3f33cfcb219a71883f214f550"
    ]
  ],
  "src/jarvisai/agent/core.py": [
    "91d176ffe1b89867df3f613d72ee03ffe65f4616965776270199ef36fd670cd6",
    [
      "c0c3abe437e868edea813a12cf3ea463a67370b126ef0298ec9b0716791265db"
    ]
  ],
  "src/jarvisai/agent/nlu/__init__.py": [
    "90bd4d7ce94095ca046142aae4f833f0a5684d41c1f89bab9d812a67ab19b046",
    [
      "823303900a78e0c49dd172f04dc8658399dc0e79fbde146890aa4556f5fc823c"
    ]
  ],
  "src/jarvisai/agent/runner.py": [
    "a3413a21c5a5e2e82ba8580033f462e17e08bdedec401f35b4943de1f266e022",
    [
      "ac8e9aa6b6c9541a49862fb84b840ab89ba2f87cf76d0944029f39e501f617b9"
    ]
  ],
  "src/jarvisai/tools/builtin.py": [
    "b930044ed8c92ca3c1873af502204319556c2b403c7eb3f6eac3eb2a8e9a283c",
    [
      "10137f3c495405b95fa931fbf62839250f66ba0185e37cef3dd0e3f9f3c56fa5"
    ]
  ],
  "src/jarvisai/ui/main_window.py": [
    "99c244f063209a905245541cd4a0c9236aef9a0187d94d9a71b926a16633c6db",
    [
      "841ec7caefbb069a4a9d5e2e56d77e57a3b56a3dcecc539679c889c21bd9523c"
    ]
  ],
  "tests/test_free_core_expansion.py": [
    "6a03e993d1f68ad9f43cc28a103d109634885b4821e84c7ebe0dff686897f1f8",
    [
      "efaafb4f0d40938267ee95c0c32cb3742349ded2fddaa842a18809e48fae1c8f"
    ]
  ],
  "tests/test_rc63_interactions.py": [
    "58bc7a54059d9ad845f7ad08f1caacb8421d2becc44b7b61baf848fc7f5e2763",
    [
      "86164e2a553f86a126b6fe80974527249f6fdfc4e7b7fbb0c2421529d1dd0a03"
    ]
  ],
  "tests/test_ui_smoke.py": [
    "39a8bcb728e7a4efd8162197f0c0170702e2a912f061ecb183b42f900e7812d4",
    [
      "31b4947e3ced88eeba8b831b5dfecd82249fb86a34230460354d7702ef908fda"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc71-", dir=target.parent)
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

    backup = project / "backups" / f"rc71-{uuid4().hex[:8]}"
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
    print(f"RC71 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
