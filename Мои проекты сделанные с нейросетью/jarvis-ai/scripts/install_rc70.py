"""Обновление исходного проекта JarvisAI с RC69 до RC70."""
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
  "RC70_REPORT.md": [
    "3626ce3abb3c75d50c0065d9ac2fcc4300de6ace300315a269baa7a9adac4338",
    [
      null
    ]
  ],
  "README.md": [
    "ab9509e9cfe5cbeb2d6a0e76a9b740d205f13e93d4dbfef65322032773d2057b",
    [
      "508eb10795eb8c2b9078466a52776681535c349894f85d36e6c08dfbdd6a3e93"
    ]
  ],
  "src/jarvisai/__init__.py": [
    "e2073282255beac5d48e56bf7cd481df11145fe3f33cfcb219a71883f214f550",
    [
      "ad5f959e6691300fedf624d655c04dbeefa488a4480c170375563e54cf33f0b1"
    ]
  ],
  "src/jarvisai/app.py": [
    "33bfd505601bc2057cc80255d5ccb0bf86bd3b5322818a7c738d3595e935268e",
    [
      "246fc80f24823b0fc4077b3eae17a6d509e17c211f668eba7e53af5b12ec044d"
    ]
  ],
  "src/jarvisai/audio/manager.py": [
    "782671c4676aef853e12647fe6825e29f8d37436a11b6dcf1faf3ff49509f0ff",
    [
      "05ad5255a4f5b77cc4831d792630bdb32e2ef8d8381d3350343e1d38a68bd92e"
    ]
  ],
  "src/jarvisai/audio/mixer.py": [
    "07bc128543f7204f1e8c4df975dc884bdc241c247ed647904d4fcc753581e327",
    [
      "87e40318c4a75961aadac57c96da22c5e05af75f6f51a1314b7278eafdf72a40"
    ]
  ],
  "src/jarvisai/audio/synth.py": [
    "214b42aae42f458ef1a1614a5a2f19f121c2ce02eb90f6b09c60ceb3a78d5fe8",
    [
      "06a3a0a9f98be6f2e3ff94a0fb9478f1d5f25bcdf048ac6fbfd3c228e9390f0e"
    ]
  ],
  "src/jarvisai/i18n/strings.py": [
    "ea0947e4b160280e134f026cf3e4c1488f18e8172f6aa9db73d39bcf468e9fe0",
    [
      "41853d65a66be24ee1565906a0764bbf4d81e313cae20dce1959a726e488eb36"
    ]
  ],
  "src/jarvisai/ui/bottom_bar.py": [
    "a8158d25f7ee2ac8291f3c5b9e4e171614e11e758015e6581cc5ad1f39ea813b",
    [
      "3741299add6ac8e3f511f89de1ea009560fba27bea5fb362daf060714e7c2f03"
    ]
  ],
  "src/jarvisai/ui/icons.py": [
    "49540da7ab0da9dd03050212036bec9b9e94386e555b4f8057d3a4045808126e",
    [
      "6cd0e0c196b63a186e4543c058c06b0ced737600876c36c1750173e8d8aa137d"
    ]
  ],
  "src/jarvisai/ui/main_window.py": [
    "841ec7caefbb069a4a9d5e2e56d77e57a3b56a3dcecc539679c889c21bd9523c",
    [
      "f3da1514707844709e555b4991fe0482b8d3e1c516418ffd0812ccdfa02d8f96"
    ]
  ],
  "src/jarvisai/ui/pages/chat_page.py": [
    "49aa39fd6c2def1739a282ae70518989a007efc563dd4f6fee4436f7208e6599",
    [
      "e1a5c857988b4916072d135b67da40b16abf20b54474dbacbc8d23030f38583b"
    ]
  ],
  "src/jarvisai/ui/pages/home.py": [
    "a18743b51c45f1a8b981daef77b5d9e327ca194153bbbd0ac6e907cecde906ce",
    [
      "41e0b4ac7065258f5e748a16787a95e2c4e7546530cec2b511bd98b906a3fb4b"
    ]
  ],
  "src/jarvisai/ui/pages/settings_page.py": [
    "e5f1d1937516375e3bdb0c4c2a17d309916c1783ee26495712b6f300cb4f1e5a",
    [
      "8a17f223e52aef631042c1439ae006233deeb6e1dd0d290b640f9b43e341993f"
    ]
  ],
  "src/jarvisai/ui/resource_panel.py": [
    "a03a93f9b1a36dfefae6742123317216e557152a85f9500819ff0c2de44e2ad4",
    [
      "707e062624f9d0c8641450a16d30b87f21d0c2bcc70c3be15475da021b1c051c"
    ]
  ],
  "src/jarvisai/ui/theme.py": [
    "35c9a2723afd9e6404b5ce583cc1c9fdbac582eecc88ae44449bad8f4a7d71ca",
    [
      "42d4fcd93f599c24fdbd5874a5de4970032043831ace2caf79b8b26c88a7bb56"
    ]
  ],
  "src/jarvisai/ui/timer_badge.py": [
    "e412e78264ce3f2cc204a93a4ec9c8c7eb91855453ae0e585163b8fe5fa28cdd",
    [
      null
    ]
  ],
  "src/jarvisai/ui/title_bar.py": [
    "fc31a0834625c497d9940104cc27a4bad1cd8bbcba7520bd3702e77e9345ec9b",
    [
      "0b6ed1b7b962f345989a750417825c28d2e5e5dfbc24e22d6ea270e297d00ca2"
    ]
  ],
  "tests/test_audio.py": [
    "8703b4a3e41b0d988381f1aa6f23571e87c0d4b517e9ce573b2a63d194709ee5",
    [
      "a7f426b3d74d4b13a97b6d5fb859e30ebcdff3f75d4958a9e7e6519e0291111e"
    ]
  ],
  "tests/test_ui_smoke.py": [
    "31b4947e3ced88eeba8b831b5dfecd82249fb86a34230460354d7702ef908fda",
    [
      "2d6dd15f1512a6463aab5207e596426f120ccc586a0ccc0f3595057379c8dbb2"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc70-", dir=target.parent)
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

    backup = project / "backups" / f"rc70-{uuid4().hex[:8]}"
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
    print(f"RC70 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
