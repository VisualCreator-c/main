"""Обновление исходного проекта JarvisAI с RC73 до RC74."""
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
  "RC74_REPORT.md": [
    "d2d5aa275d9088e4d79efa19b7fb27de11f08dc86107a8d9b908b9c86c16fbac",
    [
      null
    ]
  ],
  "README.md": [
    "f998dd5910bb2425c274a061c32bf3ee4500fa79817430bae3017c033c23f67d",
    [
      "54b0543abb2d75d8f8024b6514905129ff9f7af52834241b1fde722831075a9f"
    ]
  ],
  "src/jarvisai/__init__.py": [
    "8337d8ee262a3ee9437c3c6052291b0b3ed2e8f03adade7fb16986c28885b625",
    [
      "a9a9d8f596cad67782c2b7dc357f42d096980280681c684efca50115d432a90a"
    ]
  ],
  "src/jarvisai/i18n/strings.py": [
    "142b9a1fb7fe8e08cc36e07d42e7fbf3430eb0b6a5020e0ab74e614a92b85858",
    [
      "6fced7db2971a51c2375fdfe5677992d96cab7c7233e47ed02ad0c852ffadd6a"
    ]
  ],
  "src/jarvisai/i18n/subscription_strings.py": [
    "b00ce46996b61c120b832d08d120dfdb6a9812e4eb9b8c67c10af4da220878bc",
    [
      "6f2a200b6d310b07c321a1331ac3aa92bf3d17e8c8b18720288b293e193bd1cc"
    ]
  ],
  "src/jarvisai/settings/schema.py": [
    "a2dd3f90543c68d6597155e866fa4dde05cde2baba90ae9f0fda1650c0485a43",
    [
      "3f7f58e32d476a2e79a32aba192cdbf8a10957b34576b6d99d245dc09bbea936"
    ]
  ],
  "src/jarvisai/ui/animations/background.py": [
    "71b0615c061929c312b2af9a18cbd10c2b15e61b47254300e61311bd715f3ba0",
    [
      "426c54d04b5fbc4edcd474ca62edfae6b28ffefee06298545a0fbea03d6d2868"
    ]
  ],
  "src/jarvisai/ui/animations/engine.py": [
    "6a4c856b4bff4168f042b88227813c86d1816f37fcdd983ac4459095bfa14962",
    [
      "e3caa0c4d70e595f2c0de891b30309b27e4df41176c83b0646db2dcf797d6f87"
    ]
  ],
  "src/jarvisai/ui/animations/sphere_widget.py": [
    "c08f133f4dc5e1b83c155dba904bed079dc7608bbbfe1cd8b23f1589e065e170",
    [
      "ac44fb50e61a4ae6e70fefebb009f5f2ed35fa7e755756b6cd5e2ad9fa4d5096"
    ]
  ],
  "src/jarvisai/ui/animations/winter.py": [
    "accc267062bfedbd82f0a7ca82ffc7723f87ee85c270d99a88b963917547a590",
    [
      null
    ]
  ],
  "src/jarvisai/ui/main_window.py": [
    "bb90ff0e4bd560509ad0c88c9f9de2c5b5c33ed8440482f70758536b69759860",
    [
      "84201a517ccadca08b4e0ade5f48036953ee157bf11441c32539bd3fa07b8a44"
    ]
  ],
  "src/jarvisai/ui/pages/settings_page.py": [
    "4bb75568624280cbd06cae2a625cf2d01363bed0aca4ff8c0bd94f74e2b44caf",
    [
      "bc710762f357f3a1d71d355eca2106651217c28f2230d1028edde64a37c9be5c"
    ]
  ],
  "src/jarvisai/ui/pages/subscription_page.py": [
    "ab1c5009ea286c22ec6a9e354de02722896f34fe56c89ac46e69085256027e3c",
    [
      "e202ef203c30e75d1a50b46f643eb4bc9accd9b232c896861f3ab642001a5ff6"
    ]
  ],
  "src/jarvisai/ui/resource_panel.py": [
    "afce7af5c985e86f62fd46dc7763a5bf524d929ccd1f5ea6c7bae386460d201c",
    [
      "a03a93f9b1a36dfefae6742123317216e557152a85f9500819ff0c2de44e2ad4"
    ]
  ],
  "src/jarvisai/ui/theme.py": [
    "bfd77b89781d9f1170ae46e04a25dae5ada5d8b5839f546395bea1f4029bbadd",
    [
      "f1ca54610839f9c6622e3aaadd68d03e39c7d0f49d5fcf9329a6a7034744218b"
    ]
  ],
  "tests/test_animation.py": [
    "7e681e731763f219a85d0440cfc60f36a6ff0a6b702bd94b9be098c11c75c24a",
    [
      "5488b97ca85de693b6296cdef63059bf0d49c65be3e59fc81c7595b3bb384803"
    ]
  ],
  "tests/test_subscription_ui.py": [
    "54f51ad94ade38d151d606e32983c410a0460a89c6f4dfc1e375214bff6abde8",
    [
      "d037e7a4561d7b659d1551d64fbe24efaea07209266287087f3fac3fe49f5779"
    ]
  ],
  "tests/test_ui_smoke.py": [
    "81397d09338c1487f48d4c63325c1a31851ebc8f56850f3f234724efe6e87b4f",
    [
      "c72a1f611ac784e109a5decc1cddd24528e7931ee5d5d4498d9389d76390beac"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc74-", dir=target.parent)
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

    backup = project / "backups" / f"rc74-{uuid4().hex[:8]}"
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
    print(f"RC74 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
