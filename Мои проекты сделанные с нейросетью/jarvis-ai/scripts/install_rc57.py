"""Обновление исходного проекта JarvisAI с RC53–RC56 до RC57."""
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
  "src/jarvisai/__init__.py": [
    "18c4275f2cde83030f881484afd86302f258089a6b87b88e359f91a6580838c1",
    [
      "662ace1b7876edbe7fc7230043ca4b61a483d2b020a86860fe114d99b3f01f4e",
      "b6b85a330ca99511ed9739c7dd881c2cab01a12db78767ba7d0779e88c0f135f",
      "151c52552422c413ac44f9272aa6a4acec2f6b236d2798324750cb5392a6878c",
      "efb1d34e0bbd1cbbe38ecc46f505016758a1b5dfe170c175beff114d1c28ac9b"
    ]
  ],
  "src/jarvisai/agent/core.py": [
    "6e9bf64d360198b14f9e320db19297ef97fc46e59f656c1724bbe6fc7b31858e",
    [
      "02094555373966a0fc456a83d30c2a7afacf68b3100c4d9ca69439e644a39fc1",
      "6e9bf64d360198b14f9e320db19297ef97fc46e59f656c1724bbe6fc7b31858e"
    ]
  ],
  "src/jarvisai/agent/nlu/slots.py": [
    "dddb5cf3385feccb337c123fef4c94cad8dc9ecee29c1edf002b23c969fbdbc6",
    [
      "04eb1be0608a6a5fb71d0b13fe012c1943e6f7247e9cad4655567087196c8fd5",
      "dddb5cf3385feccb337c123fef4c94cad8dc9ecee29c1edf002b23c969fbdbc6"
    ]
  ],
  "src/jarvisai/agent/responder.py": [
    "b2c61d31a14346976189bf8ebac779755ae4e2dbed742f5b0d9a2f37459136ce",
    [
      "1ab67ba0c177865b4989a3d8287d5068516836aec9b97e36f9d290dfaa7f8edc",
      "cd2dbd73f8e2e3053540f5a0c1057f17dc6278f8cda878cc0869df48dd36507c",
      "b2c61d31a14346976189bf8ebac779755ae4e2dbed742f5b0d9a2f37459136ce"
    ]
  ],
  "src/jarvisai/agent/site_task.py": [
    "567fee03c239452668a8a6e006be1b2725c55c9806f8a7600e1b9141c69b241b",
    [
      null,
      "6670f473767ac71f3f86a800b2ff138ed5f7f2c7f03fa94c3ee30aebe1a728c5",
      "d4d36a264c4456c860242d88b9d32c1d844035a75d77acd3bea2a40ff7923c2e"
    ]
  ],
  "src/jarvisai/app.py": [
    "348d1e40c5a0bf121e70fa4f72ea7cad6743846513de8731d39bc83bddf4710c",
    [
      "6dcb00c0abd816e4831dd6e769829afb82ae53d26e6fb6b1711decaa8ea28e14",
      "348d1e40c5a0bf121e70fa4f72ea7cad6743846513de8731d39bc83bddf4710c"
    ]
  ],
  "src/jarvisai/tools/builtin.py": [
    "db1b196fab6a25f257ac1b14c25ee5d21a49694003f17826a991a77019886ac8",
    [
      "c7c41447bb2a131b66ff855a9c84f78836061248d83baa4c112a14763a52278e",
      "a13dbeff7690417964218642ffedb14698cc9716cd5d1c791918ec47123c6a51",
      "0017e220e84773fdbac113b7c43441608069098efcf6c8d6437842c185b3bc15"
    ]
  ],
  "src/jarvisai/tools/catalog.py": [
    "a9853a53512862094a335b32068e744fff38dd204030fa37378e84bfbdf7405c",
    [
      "60880f8ecd75c6705cde71b956027cd3b87c693412dad05ca95fe116700f2b5d",
      "a9853a53512862094a335b32068e744fff38dd204030fa37378e84bfbdf7405c"
    ]
  ],
  "src/jarvisai/ui_automation/integrations.py": [
    "d2666f33dd83d4e894faa090ccbb41ba38634d57f1bb3559c67b4326f078ab1d",
    [
      "34b3884d2f5bf9ebd3627ea929fbeeb97855a1289cee300e3179d6ec710239f3"
    ]
  ],
  "src/jarvisai/ui_automation/site_task.py": [
    "b8376fae2b1d3a243c5ba7db78a5032837dd69ea81b62538eb1927c3e02691d4",
    [
      null,
      "8f176dcd3db7a58ea2593de4f7a6b5b04b9e33bed5e8a08ce9d782c2cf9d963a",
      "3fbea67ffe4c5e39e0b96d310d987ea7b083ceff27367532d2230ec3641e152f",
      "f5d044549af3a1370c8a2089ea925a8d6cd95bf53697e1cb3dd583047ff1c914"
    ]
  ],
  "src/jarvisai/ui_automation/windows.py": [
    "f7152f3a38e8875b6805fb2f0fc5132cb7e4d30abb8e464e2ea15def5b272c73",
    [
      "15323ddca130783d463c8fbb80103fa993f20f6e8354a3756ad803e773d74286",
      "f7152f3a38e8875b6805fb2f0fc5132cb7e4d30abb8e464e2ea15def5b272c73"
    ]
  ],
  "tests/test_site_task.py": [
    "e4354748c5486d8ade0bd1eac8dd024e94f536b765c7958b5494e379bf9a85fa",
    [
      null,
      "943614131207ea08e68d101fdacaee862016d13f9eba265eb2fb991808932b47",
      "7c9047fe33614d053fbd1d2a5476e798ff9955787b2b9ac0488b20a18f6d1a9c",
      "6534cb1f752f85210bbde90adac6cacdb4ff9e6b3095825eede9b728a691faaa"
    ]
  ],
  "tests/test_tool_catalog.py": [
    "f36b39ba505a5db632ff7f5bdee2ade68e7941d77699b5210bc2ce73c2eb3af7",
    [
      "ee65bce8c366c978cf309b8c6d18ef779347a004239fa4073efce61d0a7c6623",
      "f36b39ba505a5db632ff7f5bdee2ade68e7941d77699b5210bc2ce73c2eb3af7"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc57-", dir=target.parent)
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

    backup = project / "backups" / f"rc57-{uuid4().hex[:8]}"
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
    print(f"RC57 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
