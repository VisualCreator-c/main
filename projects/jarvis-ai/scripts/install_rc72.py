"""Обновление исходного проекта JarvisAI с RC71 до RC72."""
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
  "RC72_REPORT.md": [
    "b80c67fee83c6199108e846f3865b150e2c29f85b872cb5e2af253292d01e345",
    [
      null
    ]
  ],
  "README.md": [
    "d216df74526730fcd4c1bb01ce31ec3b28e777f63be7a457503cc92b94d97ce6",
    [
      "177c602f78d315a2305b66e3abeb4fa3bf71b1a76a70ae6067375f8f30d4c6f9"
    ]
  ],
  "src/jarvisai/__init__.py": [
    "bc07db05b735840ad5fbbdb995fb7ccd9e1d4455ef946a664094295e13cb6af6",
    [
      "61fbfebcf1c37f34f241b03d0365cfe4b9cf8b6bdec81a896079f0be1f6b441e"
    ]
  ],
  "src/jarvisai/assets/JarvisAI.ico": [
    "75a02c7a065d1674142dd7612eaccde9283a3d02c70cdb3e1229fcaff8b3243d",
    [
      "44770b5f7e0923ce19e20894f3f5713457e54b154fd1872fc665832e0a8bff3c"
    ]
  ],
  "src/jarvisai/i18n/strings.py": [
    "6fced7db2971a51c2375fdfe5677992d96cab7c7233e47ed02ad0c852ffadd6a",
    [
      "ea0947e4b160280e134f026cf3e4c1488f18e8172f6aa9db73d39bcf468e9fe0"
    ]
  ],
  "src/jarvisai/settings/schema.py": [
    "3f7f58e32d476a2e79a32aba192cdbf8a10957b34576b6d99d245dc09bbea936",
    [
      "48cb166d3db971cc599caafbdf52aff311d9b29aefdae65a40ff649d045fc479"
    ]
  ],
  "src/jarvisai/ui/animations/background.py": [
    "426c54d04b5fbc4edcd474ca62edfae6b28ffefee06298545a0fbea03d6d2868",
    [
      "44fca8a76eabaf269dd5ffc91311898ea4fe76c635712a29b51bb019906a7122"
    ]
  ],
  "src/jarvisai/ui/animations/engine.py": [
    "e3caa0c4d70e595f2c0de891b30309b27e4df41176c83b0646db2dcf797d6f87",
    [
      "e0796a399db928b22a265b1c3946aa2362092737efff94e3b6059a7438fbc46d"
    ]
  ],
  "src/jarvisai/ui/animations/fields.py": [
    "6757c742024989877b770fd5cb378f287579379f18dd12a77f81eb8f934ef6fd",
    [
      "3116be55e9f2b030352f72df424daf0a711f6cdbc177c5ff085f25f949b31c1d"
    ]
  ],
  "src/jarvisai/ui/main_window.py": [
    "84201a517ccadca08b4e0ade5f48036953ee157bf11441c32539bd3fa07b8a44",
    [
      "99c244f063209a905245541cd4a0c9236aef9a0187d94d9a71b926a16633c6db"
    ]
  ],
  "src/jarvisai/ui/pages/settings_page.py": [
    "bc710762f357f3a1d71d355eca2106651217c28f2230d1028edde64a37c9be5c",
    [
      "e5f1d1937516375e3bdb0c4c2a17d309916c1783ee26495712b6f300cb4f1e5a"
    ]
  ],
  "src/jarvisai/ui/theme.py": [
    "f1ca54610839f9c6622e3aaadd68d03e39c7d0f49d5fcf9329a6a7034744218b",
    [
      "35c9a2723afd9e6404b5ce583cc1c9fdbac582eecc88ae44449bad8f4a7d71ca"
    ]
  ],
  "src/jarvisai/ui/title_bar.py": [
    "76da10b0bd80f8f139ef810cf1aa54ee922978ca7c3c1b05b37bc29c5eccb793",
    [
      "fc31a0834625c497d9940104cc27a4bad1cd8bbcba7520bd3702e77e9345ec9b"
    ]
  ],
  "tests/test_animation.py": [
    "5488b97ca85de693b6296cdef63059bf0d49c65be3e59fc81c7595b3bb384803",
    [
      "c0c94612d335d3352173d865e38ea393406561df46c66b2e4a343812a58d959c"
    ]
  ],
  "tests/test_rc61_custom_themes.py": [
    "0c24dbc2ee1e4b794907125dece0ebb2009a122f1b6e817b7a6e67f84579c462",
    [
      "a970239b96d82a665684b5402668b4eb9658bd0c57633d6ea9db0f4b25f83f20"
    ]
  ],
  "tests/test_ui_smoke.py": [
    "c72a1f611ac784e109a5decc1cddd24528e7931ee5d5d4498d9389d76390beac",
    [
      "39a8bcb728e7a4efd8162197f0c0170702e2a912f061ecb183b42f900e7812d4"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc72-", dir=target.parent)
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

    backup = project / "backups" / f"rc72-{uuid4().hex[:8]}"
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
    print(f"RC72 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
