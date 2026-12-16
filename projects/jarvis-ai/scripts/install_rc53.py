"""Обновление исходного проекта JarvisAI с RC52 до RC53."""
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
  "docs/BUILD_WINDOWS.md": [
    "70c475b1184171bbadd8044108b268b1554fb39d8fe1b32d1489ff7bc78d7880",
    [
      null
    ]
  ],
  "docs/TEST_BUILD_LICENSING.md": [
    "aa249acf3d528ed71351659efdca29f12dfa60fd98b37e8f0555ce33a6aec673",
    [
      null
    ]
  ],
  "installer/JarvisAI.iss": [
    "2ae210e120e686605ae5a99682c248302b7f5e97c241fe42fb5e8e2ff047f9cf",
    [
      null
    ]
  ],
  "installer/JarvisAI.spec": [
    "44327060c978a76f9ba6a2086a7f22ef0888c24f01e1af4c8835d25b77debac7",
    [
      null
    ]
  ],
  "licenses/GPL-3.0.txt": [
    "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986",
    [
      null
    ]
  ],
  "licenses/Gemma.txt": [
    "d0d54d70f11e3fa8f19c0fd6a7c5921b9ce9c53d1eb7fce48d931bc9390357ab",
    [
      null
    ]
  ],
  "licenses/LGPL-3.0.txt": [
    "e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118",
    [
      null
    ]
  ],
  "scripts/build_windows.ps1": [
    "28a1815739042c3d349807642ab35490a52aa149664be6ed86d7bd895e08741b",
    [
      null
    ]
  ],
  "scripts/check_test_package.py": [
    "c3b646706bbb07f0aa250d795903cab8227043ebf7c0bbceff16e1bfc6c377c7",
    [
      null
    ]
  ],
  "scripts/license_tool.py": [
    "fbfda4ee0f79d914ecbb7f933cc94323ac5a3008bf01b8ff383044885211c96f",
    [
      "bf029c9566f6e9920bfadaacfb8f037d04bbb8b5066534daf7b0d28af436b587"
    ]
  ],
  "scripts/setup_neural_voices.py": [
    "696f9b480eca75227c653b1c37cc8d290a697f37ee74d4ef83ae4fd4355d4ac0",
    [
      "3926f0d759d2565f57329e521d64af818ac82bc5a1a6e33d020b6b38a873a581"
    ]
  ],
  "src/jarvisai/__init__.py": [
    "662ace1b7876edbe7fc7230043ca4b61a483d2b020a86860fe114d99b3f01f4e",
    [
      "3d98b1ed2c62ed67de7146e71bf9351d7ee8038300d73b870ef3a4f7ccfc3ae6"
    ]
  ],
  "src/jarvisai/__main__.py": [
    "cd3e8c000c8c8beb1a09f85a6d53505dd925d1413f73dc288fdb48cdab40d1b9",
    [
      "fb41dfd97e2d626af901b3304a2e7b64d004b80e0ab5311099f3006848617b14"
    ]
  ],
  "src/jarvisai/agent/core.py": [
    "02094555373966a0fc456a83d30c2a7afacf68b3100c4d9ca69439e644a39fc1",
    [
      "1ecb384548c982450a97247f0d269da08b1debad838cb78f19b8c61437970337"
    ]
  ],
  "src/jarvisai/agent/nlu/classifier.py": [
    "c46b92f5b56db8e7196f95f7995da8bcafd00484480c4553cba0beecea313348",
    [
      "b6c1cff5c04c0a47999e745d3785bf6ecf2781040d6c58ca90bbf75bb3448ce2"
    ]
  ],
  "src/jarvisai/app.py": [
    "6dcb00c0abd816e4831dd6e769829afb82ae53d26e6fb6b1711decaa8ea28e14",
    [
      "d14b54fc188d6e33b93b36a22692974abcb39ced0a07a17fb9c721830139df3a"
    ]
  ],
  "src/jarvisai/build_flags.py": [
    "1709f7e628c0ef3ebc5446e558dce9d0da349d0f6747dcb6cbcc2a788c5cc0cd",
    [
      "c6b60c22481f224cdc8d8c99bfbc433dd6b001917ef44cf29bcdef97890b67a3"
    ]
  ],
  "src/jarvisai/chat/local_models.py": [
    "b4a6c941f70f428e5fce32dce850a26b078a65633e9f9e4a6ff634697193e47b",
    [
      "43b660325227590c3468c9f360b7b1bc1c2c8780b6910b5311945e9cecd5a433"
    ]
  ],
  "src/jarvisai/context_testing/service.py": [
    "063ac574a8192a509d7a586ca6035caa2fa5603d66ffe1e24600bd7ca7777f38",
    [
      "b75adb961f7e8af25be23ccfbf89d4c82e0979ca41ccd2bb76af117a0bf965f1"
    ]
  ],
  "src/jarvisai/diagnostics.py": [
    "07d858e59c68e0b85ba2b1ac02bec3e9623c090ff737b330717016111158adf3",
    [
      null
    ]
  ],
  "src/jarvisai/entitlements/plans.py": [
    "3a52ef93f5e55607e7a530b6b966ba029db3301177b8b0f690db89c8061b3c0c",
    [
      "c56dd33b73b7c208ccdbbe68ad25d8b1d65fa813624a39bc99074e3d87c6b961"
    ]
  ],
  "src/jarvisai/i18n/strings.py": [
    "00d4ad5d8420485e13e772055170ba23af29dbdbfeaaa985b4822a09e274ec8e",
    [
      "086bd7a8a38c73a2a1f98f91cba978cce19bb74792809b851650605ad20c60db"
    ]
  ],
  "src/jarvisai/i18n/subscription_strings.py": [
    "7b5a62e0262f37f8d0f8ecba59c44f4f25468f740a08a53e1fefca659694fb8f",
    [
      "49a0ae18ebd57832d68bad9bc0b33c85c31ea2a38043ba5a73228be7852b2990"
    ]
  ],
  "src/jarvisai/licensing/tiers.py": [
    "d876b02854be5ab171396daf861be62b29ac6144deccb733ed64cfaa4e29ce37",
    [
      "0ca8d49fbca1b7ebaad21c7fa5fde721c46679c5fd53858966f6a26c33c8dea8"
    ]
  ],
  "src/jarvisai/licensing/tokens.py": [
    "2b1666566f73cb143ea8154d30f8267252ddcba70f6b739f4856379d25cb7226",
    [
      "f6276aedd78b88f83818c810528472cfe9cf612d6ca7282344a664b8809f6640"
    ]
  ],
  "src/jarvisai/licensing/ui_preview_keys.json": [
    "ca3d163bab055381827226140568f3bef7eaac187cebd76878e0b63e9e442356",
    [
      "37858ab97399b4f6086f3489c27f029a3d83839cffb3ed5cbc3afd9ff8c00a73"
    ]
  ],
  "src/jarvisai/models/suitability.py": [
    "61ef68f48989791fadf31bbf694161e194e9bcb36a529cb34304b73bdda30be7",
    [
      null
    ]
  ],
  "src/jarvisai/settings/paths.py": [
    "ed98210ed22a670e66e8827c0957e8627487cfdef335be17b44a34c81031279b",
    [
      "5daf2ddfb8bb72a74424d73d95feb8981fca88a3ae431efebb1e008e935041c7"
    ]
  ],
  "src/jarvisai/tools/catalog.py": [
    "60880f8ecd75c6705cde71b956027cd3b87c693412dad05ca95fe116700f2b5d",
    [
      "31b31af2bf39815231cfd15f25a8120827ef7307d21bfd56e1956e251a80aedc"
    ]
  ],
  "src/jarvisai/ui/main_window.py": [
    "fa58ca4345d9e7a2a33682b8969df6c1ba1b33ed7efc00852474bda17333e719",
    [
      "9b9ae1ec94788b1ff6fd489a20d7f888d5f588779a24264ca759a1f56862b55a"
    ]
  ],
  "src/jarvisai/ui/pages/chat_page.py": [
    "208026434203bf5f8b1cf0d5a8c67bee9c28f0c01d239beb028c7365050c4570",
    [
      "a2e3cada2b9541657636af9ed68d9b4ec5d8b0af17810d8b9773753d9f218438"
    ]
  ],
  "src/jarvisai/ui/pages/settings_page.py": [
    "8ae77970ca7fc0e92028c68012d10daf99f184e4153f8e664da31771bbebe171",
    [
      "577c0985386bd1dfe71b4e70e24490aede37641b6447b9f3cc0e34c1c9448586"
    ]
  ],
  "src/jarvisai/ui/pages/subscription_page.py": [
    "d57cba46ce7244d46cab3ceeb64c4ce37baea2e2634a3b1f5533e8a7c2d093f6",
    [
      "8df629a6539dc7c8f86e733cd796391807d05072b7b3e06299ec89f69362aeb9"
    ]
  ],
  "src/jarvisai/ui/title_bar.py": [
    "0b6ed1b7b962f345989a750417825c28d2e5e5dfbc24e22d6ea270e297d00ca2",
    [
      "21f36dcbfef2ec8b73a4241c5111fef2fcf1702b2803940e45c16e61e83398a0"
    ]
  ],
  "src/jarvisai/vision/ocr_setup.py": [
    "132d7c3a4a8303f0ae22d8fc56f7188eeda8515ea93ac40e32acaf1ee11173c9",
    [
      "983dc6735f195a46c400ec2c2a1cad0e42b88866920ee5f200d57551d5e998f8"
    ]
  ],
  "src/jarvisai/vision/visible_text.py": [
    "fd9d5a569ff818a3091387db5e38461aacf493e36f9972ed976ae5be3a5aeb63",
    [
      "126b7728bc91c0a7d260a12dbd4a54776db1322d66a5d072cb8ec32b74570b32"
    ]
  ],
  "src/jarvisai/voice/max_voice.py": [
    "6055a5048e9c2aa088f7c1f73e9359cf0ceb59524f8f33ae86f82c7c23f03600",
    [
      "69089f23dfa95ff2d6cc6166cfcd226c216e252f376e63d1f750fadc9e516916"
    ]
  ],
  "src/jarvisai/voice/stt.py": [
    "cf5c87d6f10a9123dd04bc88c7ba2408877660532c4e9c39cfa2d81f9b349861",
    [
      "2264720fe6c8d4f96e6e3facc2c590cfa60e92672609593c0c0218ab8ca0bfda"
    ]
  ],
  "tests/test_assistant_profiles.py": [
    "148d75c885d9ec1334ecd21a4390d4e2719ff9c7a9abeda2e23b143acc5a25c5",
    [
      "34df5e986ea30814ad5f448af5700154a8860c70b557ab621107cd5113dff2cf"
    ]
  ],
  "tests/test_closed_build.py": [
    "43454c5d048c3480306319e73ea9019c98ba85c507e0737350f0023e9c44ae9a",
    [
      null
    ]
  ],
  "tests/test_closed_diagnostics.py": [
    "e23f042b1d64e601052e211b22236871479abc5a23584d735685b2562fdc6bc5",
    [
      null
    ]
  ],
  "tests/test_dev_context_testing.py": [
    "63154916456a4a97fe6b9063c5039a8862acef8f9d0dbe74bf02ec4f0ac06b60",
    [
      "5cde3806a54b5eab3b209ae7b615a54d1974ab130fea37b5b8a5a24b6d643003"
    ]
  ],
  "tests/test_models_licensing.py": [
    "88c12db9ccc08e695d6a269f0cfa1c314d46d017e34951c99e25f737fef466c5",
    [
      "80940563598c124e69b7d811cb6a7df7bfdbe274725c9d4e389dcc147e6f4351"
    ]
  ],
  "tests/test_stage61_local_models_power.py": [
    "774dd8975c9a2a8b79f15002891db789b3e6c61e8da1feafef1bf36fb09ef1ba",
    [
      "6e409b1b2edd9cfc446758cae6d98b5dd2e354795cdf06d15cd37970f3481f55"
    ]
  ],
  "tests/test_stage64b_safety.py": [
    "219e08856515f461e594ab925dfd24e17683f14bc7438f782878218014ee0e40",
    [
      "c13ef48cd0aa968d0685cb081e38de1fb332099886d3cda48f15e05aa1df4a8a"
    ]
  ],
  "tests/test_stage64d_reliability.py": [
    "5f89fe3a4dc965dd86b6d812454ad8a2cb32f73d67f85cbcf63f4064176465c0",
    [
      "e4fdcb58f80ced70a1dcdb17f9196035ebb359ac92c0962f0602f230b87c4f89"
    ]
  ],
  "tests/test_stage64h_progress_install_thinking.py": [
    "7e7fb36f515dd4a54bb8bac159ee0e181e711abb1de5a5682626d03165560a87",
    [
      "2a60c3f729716f54b2b79b92558093487c7c37ef5babd0b7595a3e305f2d1ebf"
    ]
  ],
  "tests/test_subscription.py": [
    "cc2e080a82f828b73628961a58e373a58ea6969fd108141593b46ff4d96144cc",
    [
      "5d23df488a04d3c9c306714ec4b06b326f9354fca70098dab0453ac90908cba0"
    ]
  ],
  "tests/test_subscription_preview.py": [
    "0d19f632a519eacbc9bf13138c2596da748692247784c8d052c569496063ed4e",
    [
      "336777d554bdb73d182332c2f4426790d1458419e73503bb81c3ea7d1db40073"
    ]
  ],
  "tests/test_subscription_ui.py": [
    "8e2ded547fa8656702de28e0c899572fa42af55f06d6a6a2bd81eac4674b5757",
    [
      "88803a80b1457a03c64e67866f104149ebf1f8a11d8c2d0d902c92a766bf227c"
    ]
  ],
  "tests/test_tool_catalog.py": [
    "ee65bce8c366c978cf309b8c6d18ef779347a004239fa4073efce61d0a7c6623",
    [
      "d7b7883ec0b7a8baace3f94e58d9f271c06c564f5308dc2ad86a39236800d45e"
    ]
  ],
  "tests/test_ui_smoke.py": [
    "967ea9f35ceb19f9d56060ffd8873dd691b6b0e32c4ab335ac9eadc56150b48b",
    [
      "37366750efc934d468a5ff783db5352d1ec61792fd5630869e4a0fda31c3a617"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc53-", dir=target.parent)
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

    backup = project / "backups" / f"rc53-{uuid4().hex[:8]}"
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
    print(f"RC53 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
