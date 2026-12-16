"""Обновление исходного проекта JarvisAI с RC66 до RC67."""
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
  "RC67_REPORT.md": [
    "1aea8c26d31c0981bce3487a4ef7b47475fceb68056f61487f45fdfb39c33c45",
    [
      null
    ]
  ],
  "src/jarvisai/__init__.py": [
    "b5b6a71af2f1dde8d1e04adb9dc7d75bb5b36fda060e7244864b18d98b4eceac",
    [
      "9017028b2d207996f53fc5f49a19c133ae25729174dd69118e9fcfb2de2ed868"
    ]
  ],
  "src/jarvisai/agent/core.py": [
    "9aa41bbd0702a4759b3ce5cd3e04bf25622b6e16c811c7ad937b67e4a933bb8f",
    [
      "08533ba0edf92aacd20c2e284996b69b0d982bd75be05c211cef1afd24c025dd"
    ]
  ],
  "src/jarvisai/agent/nlu/__init__.py": [
    "1c8c8b3374a880e7ec7a2e769bb5241e7bc74a45d005201b4a4462ba8aacfc5a",
    [
      "07f67d1c6378647f0175aac23f5c61f8d448dec88ee85c8a20aaf4eff27f5598"
    ]
  ],
  "src/jarvisai/agent/responder.py": [
    "1188881e4279d32f4342f0aeb0644f5e125acd8c519fbcc939861aeab8ef0c32",
    [
      "aeb5af95342bb117d4a3bdaffd45236126de6cc0d7de2d5dda8cb9868fcd30b7"
    ]
  ],
  "src/jarvisai/agent/site_task.py": [
    "22613082f41db97ef8b792ac2b0e36086d9c779c6ca46920bbf0a805649daf58",
    [
      "567fee03c239452668a8a6e006be1b2725c55c9806f8a7600e1b9141c69b241b"
    ]
  ],
  "src/jarvisai/chat/file_attachments.py": [
    "6a1f79ac835da0bd02e1102d453b006f9da90eec185fcc5685a578f8d7aba5c1",
    [
      null
    ]
  ],
  "src/jarvisai/chat/local_models.py": [
    "245a1e367070c9502d594f4551b1cfab1c8b70a1ba0f556d6d5a685c99b4caf7",
    [
      "34fdbcdb2e98b3ec03580a7031f69a6958b65ab8be83c4b095181d1e1c0a6a92"
    ]
  ],
  "src/jarvisai/i18n/strings.py": [
    "2c89c0d4d1dc1171fe0a4bc9ee5dac38f5c1d12476ccc7becd9be28a2bd1aa88",
    [
      "b4bc071e59e10dd862b2be27f344502d53c3f1e03e49e6ce0b464e8d10061afe"
    ]
  ],
  "src/jarvisai/i18n/subscription_strings.py": [
    "6f2a200b6d310b07c321a1331ac3aa92bf3d17e8c8b18720288b293e193bd1cc",
    [
      "518da8811b700cd83d4aef3e0ad615451722bcca720325c721aead55535aee27"
    ]
  ],
  "src/jarvisai/storage/history.py": [
    "f5cb17343f515700bda5bd69ebf58f6fbbc860645ca1a4eedc2534c626ee46d8",
    [
      "41358106ef48c56f13af83ee9dce8621c9a7b11bdc7cde514771d239c2c384e7"
    ]
  ],
  "src/jarvisai/subscription/presenter.py": [
    "bcc72fb74cafd8c90d057cdc0f8502610bffcd626a6a83e2950c6236a0521002",
    [
      "951d80b94d596b9afae6802d4dbb0382a5c7202543951dcbe8f3b75918d54eeb"
    ]
  ],
  "src/jarvisai/subscription/service.py": [
    "e0c09c28437e6181db0c7bd508241865d78341e2e2339feaa412d936ad539e05",
    [
      "cd7ec8682d2ab90780e8af583e4d14ac755cf2b17a800a35a3690b9531585d9d"
    ]
  ],
  "src/jarvisai/tools/builtin.py": [
    "b7719fa9e0832e2675a42fe804f70f9b8f4c4cbff3b2700b025fdb2b390d5d35",
    [
      "97a043907e48e402f22534cde07cc0a146e5a713f594d14f2f023a8a4026a4d4"
    ]
  ],
  "src/jarvisai/ui/icons.py": [
    "6cd0e0c196b63a186e4543c058c06b0ced737600876c36c1750173e8d8aa137d",
    [
      "dcf3ceb86825bb073223fc9ec6a32d9e149762e5f2ef9906089821046ff70972"
    ]
  ],
  "src/jarvisai/ui/main_window.py": [
    "f3da1514707844709e555b4991fe0482b8d3e1c516418ffd0812ccdfa02d8f96",
    [
      "d79dcdcd2d8f9adf552c71ae03099fdaf9f9512df211ef24c937a67ca8d6b774"
    ]
  ],
  "src/jarvisai/ui/pages/chat_page.py": [
    "726e1504abb9aeb3f12bde39f9615e7761be24baa3e86f93e2fdfde3cf1c44ff",
    [
      "aec36805e45133bf6bbb2ad820561ba26d8ef5ba1af0e543b785021363b84e63"
    ]
  ],
  "src/jarvisai/ui/pages/subscription_page.py": [
    "e202ef203c30e75d1a50b46f643eb4bc9accd9b232c896861f3ab642001a5ff6",
    [
      "45b8b54581318474ec7a01acec3a6f8e8a6ebcdd1aaaecda138fb5b7adf747d8"
    ]
  ],
  "src/jarvisai/ui/theme.py": [
    "42d4fcd93f599c24fdbd5874a5de4970032043831ace2caf79b8b26c88a7bb56",
    [
      "8b1c2b065062524779317138209ca2d121f5d0f7dc202e5040f95a7948860eeb"
    ]
  ],
  "src/jarvisai/ui_automation/site_task.py": [
    "16d2316cc74abef0ccfa0088f01cfb0d87f5d54d3081d2ddca41a7e9428e2d66",
    [
      "b8376fae2b1d3a243c5ba7db78a5032837dd69ea81b62538eb1927c3e02691d4"
    ]
  ],
  "tests/data/stage64e_nlu_baseline.json": [
    "d247ff62a76f1ef1383aec8918775cdf57dc17a526ded07908634473dd5af33d",
    [
      "1161649014acb2a49f7fc50c0cb5518845f068fb9529f55143e414f86c7fee08"
    ]
  ],
  "tests/test_rc63_interactions.py": [
    "3d118fc22075fa59464d393e7aa6090aaf131bdbe763d73a9d7f9a014c9fdfb5",
    [
      "d39e1626ea7c06dabca5e4a1c08f91a4efb9fa20aa53e2ecaa233e05c5664039"
    ]
  ],
  "tests/test_rc67_file_attachments.py": [
    "f6605670872633c06b5ad5e23ee58b84f685b4c4d1c96b9c6fc2eddce82d1308",
    [
      null
    ]
  ],
  "tests/test_site_task.py": [
    "c0465c21f6de0b68088250f340a9c3cd6006092f15f5f52b8fdc2846fdebeb8e",
    [
      "f87965d436789abab6179961f08b63de4d9ed33b001919cd152d510ae5d3f3c4"
    ]
  ],
  "tests/test_stage64e_nlu.py": [
    "47d569826aaadac2007c13cabca265da684702a84d774905646f57633f59a0f2",
    [
      "be855d517fbef1eb4e580e7d1ff76eac814c5e8b17fba8f7ca45388c24fa7dc3"
    ]
  ],
  "tests/test_subscription_ui.py": [
    "d037e7a4561d7b659d1551d64fbe24efaea07209266287087f3fac3fe49f5779",
    [
      "d6df20e3e01df1c0e9ce0610d954a5eadcbd65ed0a17b75ee7801fd2b3383601"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc67-", dir=target.parent)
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

    backup = project / "backups" / f"rc67-{uuid4().hex[:8]}"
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
    print(f"RC67 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
