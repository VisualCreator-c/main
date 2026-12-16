"""Обновление исходного проекта JarvisAI с RC68 до RC69."""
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
  "RC69_REPORT.md": [
    "83cde06c5114064635f74e258a272a4c7c0936c7d0d2a01e9ec83c4ca0d0ab8f",
    [
      null
    ]
  ],
  "README.md": [
    "508eb10795eb8c2b9078466a52776681535c349894f85d36e6c08dfbdd6a3e93",
    [
      "603bfbf2b51e5298434f0d519954b865f8a6d99a82419a529e50ca93d8730303"
    ]
  ],
  "src/jarvisai/__init__.py": [
    "ad5f959e6691300fedf624d655c04dbeefa488a4480c170375563e54cf33f0b1",
    [
      "ac4e87fc380b0a25e04d0bad2c019703e8322b00810d08dc7724a8b7e27bf57d"
    ]
  ],
  "src/jarvisai/agent/nlu/desktop_phrases.py": [
    "33447bdded3318baf824275a4a2b73743599b63275728af10f078b8cb971482f",
    [
      "c50d3c8a09d344f4d3f00197dd5f66aa34a44aa3972fdd6c8a953ba7af8db04e"
    ]
  ],
  "src/jarvisai/agent/planner.py": [
    "5a192e6bf347ad1513237b966d931dad9668018e2ab1568a9e4efb73928e43b9",
    [
      "7391bdeaedd031e06f639981e788031b0f2684c6b66b6cb17f5f9c45f3350037"
    ]
  ],
  "src/jarvisai/agent/responder.py": [
    "c6a42df8b52c7529509ae25e109c9363c5c078e96a0b797c9f83f0e68e10d512",
    [
      "1188881e4279d32f4342f0aeb0644f5e125acd8c519fbcc939861aeab8ef0c32"
    ]
  ],
  "src/jarvisai/agent/site_task.py": [
    "717fb9061b13cf61b23bafa1facf5743b084f9c1a4e20a2c3e348ab698339a29",
    [
      "22613082f41db97ef8b792ac2b0e36086d9c779c6ca46920bbf0a805649daf58"
    ]
  ],
  "src/jarvisai/chat/file_attachments.py": [
    "91ac393f78ec1d88cac4497c83a6d5210a38f47d88dc624cb854b6171ffbd711",
    [
      "6a1f79ac835da0bd02e1102d453b006f9da90eec185fcc5685a578f8d7aba5c1"
    ]
  ],
  "src/jarvisai/i18n/strings.py": [
    "41853d65a66be24ee1565906a0764bbf4d81e313cae20dce1959a726e488eb36",
    [
      "2c89c0d4d1dc1171fe0a4bc9ee5dac38f5c1d12476ccc7becd9be28a2bd1aa88"
    ]
  ],
  "src/jarvisai/settings/schema.py": [
    "48cb166d3db971cc599caafbdf52aff311d9b29aefdae65a40ff649d045fc479",
    [
      "91051ab6f910667cdd7efc91e21fdc4c114a73f6816fa1ca3a7d045320441e19"
    ]
  ],
  "src/jarvisai/tools/builtin.py": [
    "10137f3c495405b95fa931fbf62839250f66ba0185e37cef3dd0e3f9f3c56fa5",
    [
      "b7719fa9e0832e2675a42fe804f70f9b8f4c4cbff3b2700b025fdb2b390d5d35"
    ]
  ],
  "src/jarvisai/ui/pages/chat_page.py": [
    "e1a5c857988b4916072d135b67da40b16abf20b54474dbacbc8d23030f38583b",
    [
      "b18cd568e2343ca6db5f6171207cd61a7716874e26f1238902adb9c5a49a1f73"
    ]
  ],
  "src/jarvisai/ui/voice_bridge.py": [
    "74cde771f7c07a222556db91d86f396dcaac656de9e690e125939e198afe4348",
    [
      "fa32b76aeeb41b3989ffd9211b5521e5599d9367a5fe3d1fc6ca349c177ad1ae"
    ]
  ],
  "src/jarvisai/voice/client.py": [
    "da852ad8330e7e11cbffbe0fa4572748dfa765ae343ca16fbf4159eeafd021e7",
    [
      "8b27f03967e8f7f22a00b981ed69692e474a2a1a888da5ecbaa7727597c9f215"
    ]
  ],
  "src/jarvisai/voice/controller.py": [
    "baec61be47108c7edf80625025ae6a2cf194f14ac4d7be963bdbd147f4659ce4",
    [
      "f2523bc5672cc8a63131dcc99bbc55b6cebc389a79b2566b185a375c8ee9b9cd"
    ]
  ],
  "src/jarvisai/workflows/service.py": [
    "7ead971b068d20ea397b179f6a1cb9d3f7eef9978c65fee22f535214d7fa4513",
    [
      "0bdf336db33bc6ed73c3133ec1bc8bb299ebeba02cdcf8ed2facfaf945b2467e"
    ]
  ],
  "tests/test_free_core_expansion.py": [
    "efaafb4f0d40938267ee95c0c32cb3742349ded2fddaa842a18809e48fae1c8f",
    [
      "607ae1941e0226823c679c58d463678af940d7a25763e1c7058cb9b5662ece99"
    ]
  ],
  "tests/test_rc63_interactions.py": [
    "86164e2a553f86a126b6fe80974527249f6fdfc4e7b7fbb0c2421529d1dd0a03",
    [
      "3d118fc22075fa59464d393e7aa6090aaf131bdbe763d73a9d7f9a014c9fdfb5"
    ]
  ],
  "tests/test_settings_ipc.py": [
    "a1013bd37305f143914c053741d884a2fcbffec03fc3dc3fe2803cab31556690",
    [
      "7f9eb9728856d7c470d16736d1036b182fedc0da4846c06ac2356a5573891905"
    ]
  ],
  "tests/test_site_task.py": [
    "c51ef4f63629341f3bd96d73e84ac8467144e44bd1ef7ae3e73eef6881fc1128",
    [
      "d2fb607b481c0c7588dd2044d8c9618e91cf7434162f65656ee7652bc954121f"
    ]
  ],
  "tests/test_stage502_app_voice_browser.py": [
    "90b8a710acd02f07d051899cfbd24b1f6902f117e75ff30193d33fb22eb2659d",
    [
      "554fbc1b548617523717fc64b06c84a9fb3e33add92123ff3d584d89b7663134"
    ]
  ],
  "tests/test_stage66d_general_workflow_errors.py": [
    "59839708168576f2d5af1132c3be8b382817e0112a3af7b1ae5d1848d845e1de",
    [
      "d5fb36efc0c1c9256b9d89eb7224f4fb2af2c850ae07ae3ebc482b7cdb211b58"
    ]
  ],
  "tests/test_voice_integration.py": [
    "712615631a7fef8ab831233c0ec039c4210e249ba526945f2cf0e5b35634920f",
    [
      "2b8ddac35fc530edd386714412b506716b6470e2e772c1cc35029225be4b643f"
    ]
  ],
  "tests/test_voice_ipc.py": [
    "6dacb410fc4902776cf01d4c2caf34a34387e8449ee07466c4f1047b6576dfe0",
    [
      "f850e8fa20c1259c35dfccf917262e557e6e2bb928e4f1e40369f488c6da25f3"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc69-", dir=target.parent)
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

    backup = project / "backups" / f"rc69-{uuid4().hex[:8]}"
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
    print(f"RC69 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
