"""Обновление исходного проекта JarvisAI с RC53–RC65 до RC66."""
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
  ".gitignore": [
    "40adce76c46524175613c3a7a8b75bd8721db878a545e29b5fb7d47177ab93c7",
    [
      "e3d292497dcec53b6bda5cf699366312ab1eb0498a3990b8467dc5c7d09d31a4"
    ]
  ],
  "PROJECT_STATUS.md": [
    "a2cc67699cecf309e46ac62277fa30a828a45dd922af43beb04d60aae98f40a5",
    [
      "0eec6ea6fa4665f5437104ea566ef3db7a8d83ce30c88efeacc2d37ca2b5f341",
      "ebf2ee86c1ae3478e71c4a3e35d5cf8b3153014e285926d3b890d781f5469e0d",
      "b7121705c45802ca99276581418a27d5911f6e6108a9b5f4c6b4eb7e69d85028",
      "a6d1f7db5c0d73ac0e7c27ec7d6ad98702a92c9426d5336f1195decde76c206c",
      "a2cc67699cecf309e46ac62277fa30a828a45dd922af43beb04d60aae98f40a5"
    ]
  ],
  "RC59_REPORT.md": [
    "39f9f16266082e500c3101cb8620ec47156f29951b7f1e45dac8b66770cc8ce1",
    [
      null,
      "39f9f16266082e500c3101cb8620ec47156f29951b7f1e45dac8b66770cc8ce1"
    ]
  ],
  "RC60_REPORT.md": [
    "013fd1308662f93446dac4b1d4897789879bacc010a3baa3a7727bbfa786e8e9",
    [
      null,
      "013fd1308662f93446dac4b1d4897789879bacc010a3baa3a7727bbfa786e8e9"
    ]
  ],
  "RC61_REPORT.md": [
    "231e8e05e304a26c6c3e69cf578a96ffd4aeb629231b8ec9665017942c9021e5",
    [
      null,
      "231e8e05e304a26c6c3e69cf578a96ffd4aeb629231b8ec9665017942c9021e5"
    ]
  ],
  "RC62_REPORT.md": [
    "a16c6ae0540ff7145f461514ae4bffc76472b1fab28923902b0dfd26b3aa9db8",
    [
      null,
      "a16c6ae0540ff7145f461514ae4bffc76472b1fab28923902b0dfd26b3aa9db8"
    ]
  ],
  "RC63_REPORT.md": [
    "17e661ce71460c0985eec469cf12ce315fc71fe4f193b6d6b28803a9e811515c",
    [
      null,
      "17e661ce71460c0985eec469cf12ce315fc71fe4f193b6d6b28803a9e811515c"
    ]
  ],
  "RC64_REPORT.md": [
    "a9d15433e6e930056165937fb5c125713b793c15c0167e9c9b8bd3f5eab58a2d",
    [
      null,
      "a9d15433e6e930056165937fb5c125713b793c15c0167e9c9b8bd3f5eab58a2d"
    ]
  ],
  "RC65_REPORT.md": [
    "a30ffe6f5cf9f3f55541c692036f79caabf14d69a739b30e795a39cb4b1c8aea",
    [
      null,
      "a30ffe6f5cf9f3f55541c692036f79caabf14d69a739b30e795a39cb4b1c8aea"
    ]
  ],
  "RC66_REPORT.md": [
    "3a1d86d143c07ab70f7ea5fd1c1ab0a067aeb0afae08babd387b9718d7bb0b0b",
    [
      null
    ]
  ],
  "README.md": [
    "603bfbf2b51e5298434f0d519954b865f8a6d99a82419a529e50ca93d8730303",
    [
      "b0b44b4108b9e57585d17ff1f89a2413612d208c8027fcf61c792f85ea5ae35b",
      "2d7303efb4f953b48692dfa58cdf0212a8c12face7674e89f87710a9d70104cc",
      "b2b92f5313b60ce462d2016670b96ad953908eee57b429ebded8edadfb240753",
      "603bfbf2b51e5298434f0d519954b865f8a6d99a82419a529e50ca93d8730303"
    ]
  ],
  "STAGE_6_7B_REPORT.md": [
    "9ced96b831bd0ba7a6c413af7993eb018250c41cf1b6216108e76396be42dfd3",
    [
      null,
      "9ced96b831bd0ba7a6c413af7993eb018250c41cf1b6216108e76396be42dfd3"
    ]
  ],
  "data/nlu/eval.jsonl": [
    "5923cd07e03b20f4cfc53139f458469be313e22051bc317635429c99587cb563",
    [
      "4c655ad4d369bcf0e8543cc1dffbba81121b96a1c470ae6320e293eb79c74adf",
      "5923cd07e03b20f4cfc53139f458469be313e22051bc317635429c99587cb563"
    ]
  ],
  "docs/ALPHA_6_7C.md": [
    "4999935d23f0c591f4eaaa78299cb7afc06c44d545b3cb7588fad34f770c4d29",
    [
      null,
      "4999935d23f0c591f4eaaa78299cb7afc06c44d545b3cb7588fad34f770c4d29"
    ]
  ],
  "installer/JarvisAI.iss": [
    "1cc474910fbd99b9679bfe29214a4cb03a193e12199b4b614e7a8645ddd7a195",
    [
      "2ae210e120e686605ae5a99682c248302b7f5e97c241fe42fb5e8e2ff047f9cf"
    ]
  ],
  "installer/JarvisAI.spec": [
    "e8c9601e9a461f92b0d9af436834770d54cc5c87d07d02d8edc87cd047570690",
    [
      "44327060c978a76f9ba6a2086a7f22ef0888c24f01e1af4c8835d25b77debac7"
    ]
  ],
  "scripts/build_exe.py": [
    "2016268849b462fdc7a2ef77b91cb20780e17767717392f798a03dac98e28c58",
    [
      null,
      "69eb7228082a210a9e3b7b114fc5985b3795f17209ba16493e67a69797635598"
    ]
  ],
  "scripts/build_windows.ps1": [
    "cf8fbbbe1023ab06d80d8c7f2eba951b11f18b67fe4b8ca1792addaab867844d",
    [
      "28a1815739042c3d349807642ab35490a52aa149664be6ed86d7bd895e08741b"
    ]
  ],
  "scripts/nlu_eval.py": [
    "5fbbfbdb3fbd96d389f50d1cb5a392fb880e93ac22aaf368122b9bd66f9f69e0",
    [
      "8c5ce60f37765cd27b8d331ea4dbad2bfeef380268375594788febd27aed8fae",
      "5fbbfbdb3fbd96d389f50d1cb5a392fb880e93ac22aaf368122b9bd66f9f69e0"
    ]
  ],
  "scripts/setup_neural_voices.py": [
    "a64d40cee0ba499e2a32e865ffc1678840547ebf40ebc85339bea57e8a6c320d",
    [
      "696f9b480eca75227c653b1c37cc8d290a697f37ee74d4ef83ae4fd4355d4ac0",
      "b867ab8a042075370fca16734f8ff8b3ca26e8e896ec4a4f63b88829d6c5f874",
      "a64d40cee0ba499e2a32e865ffc1678840547ebf40ebc85339bea57e8a6c320d"
    ]
  ],
  "src/jarvisai/__init__.py": [
    "9017028b2d207996f53fc5f49a19c133ae25729174dd69118e9fcfb2de2ed868",
    [
      "662ace1b7876edbe7fc7230043ca4b61a483d2b020a86860fe114d99b3f01f4e",
      "b6b85a330ca99511ed9739c7dd881c2cab01a12db78767ba7d0779e88c0f135f",
      "151c52552422c413ac44f9272aa6a4acec2f6b236d2798324750cb5392a6878c",
      "efb1d34e0bbd1cbbe38ecc46f505016758a1b5dfe170c175beff114d1c28ac9b",
      "18c4275f2cde83030f881484afd86302f258089a6b87b88e359f91a6580838c1",
      "b791cbed01f9b7f9e09a036cc6396033dc5d5f4384aad30b6b480fbaf2905c8d",
      "784d9f415024f2542402e71d12332d6b38c5155cd5038167baef34d327700a66",
      "3c569c55cb4d96fdffce84866b557a1ce922231a92cd2de59fd7d5d6f7aed928",
      "7117e87c15ebd8248b480dd90d5949eb31dc043263e522f37f4e348f4a457470",
      "9698f0b43eccf1895e83a33fde55890608a35b707a511a66c39f76c5260c3079",
      "875b2cfc04710a211f981218ce96dc0c13729ed356b3e41bfb1ce194772d4724",
      "bf3f4ff0541cbf5e919965f6e2ab44095319f55ac365508b643d468ba119d26e",
      "540a89d5b65d149fc4d3b7d49a3bd355687e052e294d5bdb5e49217ec3588cd2"
    ]
  ],
  "src/jarvisai/__main__.py": [
    "7b55b861092f04bd7632b8a518d90a4dc7bd2b94d2464962873c0251d136db7e",
    [
      "cd3e8c000c8c8beb1a09f85a6d53505dd925d1413f73dc288fdb48cdab40d1b9"
    ]
  ],
  "src/jarvisai/agent/core.py": [
    "08533ba0edf92aacd20c2e284996b69b0d982bd75be05c211cef1afd24c025dd",
    [
      "02094555373966a0fc456a83d30c2a7afacf68b3100c4d9ca69439e644a39fc1",
      "6e9bf64d360198b14f9e320db19297ef97fc46e59f656c1724bbe6fc7b31858e",
      "c123601d3177000980f1aed30ecac289e02f80ff54b9233058844c141345d7bc",
      "341449e9da529c2ab3d76d3abc6b0868b7a208faba148549fe7c49be0d00ac9e",
      "0791c962deca84c87fda1a5eb15caf4b4b1f925782683dae82c41efd0ad839ea",
      "08533ba0edf92aacd20c2e284996b69b0d982bd75be05c211cef1afd24c025dd"
    ]
  ],
  "src/jarvisai/agent/dialogue.py": [
    "23cd77c359b604928acdb65761213010f8f51a59964807f9a89ee67868bf59a6",
    [
      "8f588907536b846e12608f295c40562386af2b5a4fdb1bd53fe3bba880bf00da",
      "23cd77c359b604928acdb65761213010f8f51a59964807f9a89ee67868bf59a6"
    ]
  ],
  "src/jarvisai/agent/nlu/__init__.py": [
    "07f67d1c6378647f0175aac23f5c61f8d448dec88ee85c8a20aaf4eff27f5598",
    [
      "1852707af51f32d1c00f98094299e1d30334f8e870d00cac64bc219de92e6dbc",
      "927a99fe27173808cf1b7a3c05748f908a9e1a90f6673bbb23dbfa6cd862295e",
      "06eac3789813bca699f42a0b301be3558c30ad4dca5666018784f8c8e4d13787",
      "07f67d1c6378647f0175aac23f5c61f8d448dec88ee85c8a20aaf4eff27f5598"
    ]
  ],
  "src/jarvisai/agent/nlu/browser_phrases.py": [
    "e5056cf11bd85a6411c0f867affa13fa938213ede950a294824a673e3c6ecc5a",
    [
      null,
      "e5056cf11bd85a6411c0f867affa13fa938213ede950a294824a673e3c6ecc5a"
    ]
  ],
  "src/jarvisai/agent/nlu/desktop_phrases.py": [
    "c50d3c8a09d344f4d3f00197dd5f66aa34a44aa3972fdd6c8a953ba7af8db04e",
    [
      null,
      "c50d3c8a09d344f4d3f00197dd5f66aa34a44aa3972fdd6c8a953ba7af8db04e"
    ]
  ],
  "src/jarvisai/agent/nlu/local_commands.py": [
    "9884fa744be9773eb0ff5260555e2de16a02b4220e90f02cb01af46a57a47a9c",
    [
      null,
      "9884fa744be9773eb0ff5260555e2de16a02b4220e90f02cb01af46a57a47a9c"
    ]
  ],
  "src/jarvisai/agent/nlu/slots.py": [
    "45361364037c3400b24634a6c03b18cfd55ad4e002731e1542c12a1856f5ce9b",
    [
      "04eb1be0608a6a5fb71d0b13fe012c1943e6f7247e9cad4655567087196c8fd5",
      "dddb5cf3385feccb337c123fef4c94cad8dc9ecee29c1edf002b23c969fbdbc6",
      "45361364037c3400b24634a6c03b18cfd55ad4e002731e1542c12a1856f5ce9b"
    ]
  ],
  "src/jarvisai/agent/planner.py": [
    "7391bdeaedd031e06f639981e788031b0f2684c6b66b6cb17f5f9c45f3350037",
    [
      "b1728a432bee3b2a7b74a42fd3b82010e5672ceab3a9a84e766d8c9f92f538d7",
      "66921483eba0315c51053ca3560a057db7111650537f6b5221d3c07a7ec1fa25",
      "9f75f046b75fe6e43ddbb5ef9a84a57ed8b8d9a24a0fe4ba41433d2a94b0cd5a",
      "7391bdeaedd031e06f639981e788031b0f2684c6b66b6cb17f5f9c45f3350037"
    ]
  ],
  "src/jarvisai/agent/responder.py": [
    "aeb5af95342bb117d4a3bdaffd45236126de6cc0d7de2d5dda8cb9868fcd30b7",
    [
      "1ab67ba0c177865b4989a3d8287d5068516836aec9b97e36f9d290dfaa7f8edc",
      "cd2dbd73f8e2e3053540f5a0c1057f17dc6278f8cda878cc0869df48dd36507c",
      "b2c61d31a14346976189bf8ebac779755ae4e2dbed742f5b0d9a2f37459136ce",
      "e5e2d22e7e7a01dda6a319b3515fb43fb989e73d7718be6bf59952637c856652",
      "0c36f76b2e40dc639c042290fc380f8d26a22cc7a32c0c4617878f02b8aa93c4",
      "aeb5af95342bb117d4a3bdaffd45236126de6cc0d7de2d5dda8cb9868fcd30b7"
    ]
  ],
  "src/jarvisai/agent/runner.py": [
    "ac8e9aa6b6c9541a49862fb84b840ab89ba2f87cf76d0944029f39e501f617b9",
    [
      "74a222489e9b1d9127be3c26ef0e48b90f97361ba4244066f766132de05b19ea",
      "ac8e9aa6b6c9541a49862fb84b840ab89ba2f87cf76d0944029f39e501f617b9"
    ]
  ],
  "src/jarvisai/agent/site_task.py": [
    "567fee03c239452668a8a6e006be1b2725c55c9806f8a7600e1b9141c69b241b",
    [
      null,
      "6670f473767ac71f3f86a800b2ff138ed5f7f2c7f03fa94c3ee30aebe1a728c5",
      "d4d36a264c4456c860242d88b9d32c1d844035a75d77acd3bea2a40ff7923c2e",
      "567fee03c239452668a8a6e006be1b2725c55c9806f8a7600e1b9141c69b241b"
    ]
  ],
  "src/jarvisai/app.py": [
    "246fc80f24823b0fc4077b3eae17a6d509e17c211f668eba7e53af5b12ec044d",
    [
      "6dcb00c0abd816e4831dd6e769829afb82ae53d26e6fb6b1711decaa8ea28e14",
      "348d1e40c5a0bf121e70fa4f72ea7cad6743846513de8731d39bc83bddf4710c",
      "dd944abf3b9a1f0392bd966e69e0650070c4ded65fed163551811b128879d00b",
      "e52810a1b1fd4c978db73bbc5b8d99c977c5e7b9024429b5794f964653dee7e6",
      "58870e2ea9d3051c8a9eb921a31bc098fdf70217a9d448af7e8320c291458768"
    ]
  ],
  "src/jarvisai/assets/JarvisAI.ico": [
    "44770b5f7e0923ce19e20894f3f5713457e54b154fd1872fc665832e0a8bff3c",
    [
      null
    ]
  ],
  "src/jarvisai/audio/synth.py": [
    "06a3a0a9f98be6f2e3ff94a0fb9478f1d5f25bcdf048ac6fbfd3c228e9390f0e",
    [
      "e036641a4310db720e9bb30bf25f50067cbb3373b6349bd3b766a8a6f13ce676",
      "4bc50537e346072bb3829d6b563051d75e56d87cf5da1ce288564bb21d551c01",
      "23175c94e679504620a09bab9b74d15fb0210ae5e2cdba0567d19ef10898f278",
      "963fb1f5a353738f2c450113cc72016b89ceb460a5b987576aefbd5167712495",
      "06a3a0a9f98be6f2e3ff94a0fb9478f1d5f25bcdf048ac6fbfd3c228e9390f0e"
    ]
  ],
  "src/jarvisai/chat/cancellation.py": [
    "baacb9d158589279884fe6990a6a963d342356fa0f7686909991fa63c3ef844b",
    [
      null,
      "baacb9d158589279884fe6990a6a963d342356fa0f7686909991fa63c3ef844b"
    ]
  ],
  "src/jarvisai/chat/local_models.py": [
    "34fdbcdb2e98b3ec03580a7031f69a6958b65ab8be83c4b095181d1e1c0a6a92",
    [
      "b4a6c941f70f428e5fce32dce850a26b078a65633e9f9e4a6ff634697193e47b",
      "dc2e463f43aae21443ef93a32c0f2a939dcee38bf2916a9da4f3ddba707e16e9",
      "4c3d5d7cec90e4b51fde3aa5dcb206b14046573f8670dd8d2babaebfe83eda8f",
      "e92a72e15d0df77258ae4e194c079f5e48076c9bb3ae0f17b69c321d3edeb0f2",
      "88721bd4a81d3a596add238a492e7f44ab73c8ca11a07f52b54baa363e9627e4",
      "34fdbcdb2e98b3ec03580a7031f69a6958b65ab8be83c4b095181d1e1c0a6a92"
    ]
  ],
  "src/jarvisai/chat/vision.py": [
    "43353f6dc548011b9c9a414dbd37e9320ad36ff393781ddd1a3f4a773d1e7a43",
    [
      null,
      "f648ae4a753ee61285e824d40bd6b144464c5d54483fd1a5e675e8a472073a6d",
      "43353f6dc548011b9c9a414dbd37e9320ad36ff393781ddd1a3f4a773d1e7a43"
    ]
  ],
  "src/jarvisai/context_testing/service.py": [
    "efadf025f3bbab563719c50535abed30281f940816aaab6d5f4888826ab0e560",
    [
      "063ac574a8192a509d7a586ca6035caa2fa5603d66ffe1e24600bd7ca7777f38",
      "c260aca9e04a18118cf46a60550dce39531ad1dee8a78fc287c3dc0b60d3cce5",
      "e92e6828cc6fd8144976ad384cc754e5c05ece5bfaa142979a6ec9d51d101709",
      "efadf025f3bbab563719c50535abed30281f940816aaab6d5f4888826ab0e560"
    ]
  ],
  "src/jarvisai/i18n/strings.py": [
    "b4bc071e59e10dd862b2be27f344502d53c3f1e03e49e6ce0b464e8d10061afe",
    [
      "00d4ad5d8420485e13e772055170ba23af29dbdbfeaaa985b4822a09e274ec8e",
      "d9c84b9dedcf660ee66d67426560baba50ffb3e7cd0fa1c4ee76d5043e2fdd72",
      "ac47b77a31cd537b771a46633eca82ac47834416e4f24562c31fb93b14f044be",
      "1ec41dd2aa470035e58c324e43ee68936fa069f8e21531efd2c0d0b8cfd2ec72",
      "98ed13ceafcca7492afdf45aa52f96dcc950741074de905d07da52aa92c7e751",
      "1d25fccab4c653c53f39daa6a3801b67d559eaf41b6fe620c611836015554c89",
      "0d649fb1586e9235598cbbcf30e5b6f40ca130fae69d467c37fb546895cce170",
      "b4bc071e59e10dd862b2be27f344502d53c3f1e03e49e6ce0b464e8d10061afe"
    ]
  ],
  "src/jarvisai/i18n/subscription_strings.py": [
    "518da8811b700cd83d4aef3e0ad615451722bcca720325c721aead55535aee27",
    [
      "7b5a62e0262f37f8d0f8ecba59c44f4f25468f740a08a53e1fefca659694fb8f",
      "518da8811b700cd83d4aef3e0ad615451722bcca720325c721aead55535aee27"
    ]
  ],
  "src/jarvisai/licensing/tiers.py": [
    "9de7bd8d2e1f8edfc67c7c8ab16cba4973de7e77dad80823590a6908e9eaf889",
    [
      "d876b02854be5ab171396daf861be62b29ac6144deccb733ed64cfaa4e29ce37",
      "9de7bd8d2e1f8edfc67c7c8ab16cba4973de7e77dad80823590a6908e9eaf889"
    ]
  ],
  "src/jarvisai/settings/custom_themes.py": [
    "99a3ab1b3f2021aa72c39df30b0f12a3b935a4e046b445e96e954093852ccd0a",
    [
      null,
      "99a3ab1b3f2021aa72c39df30b0f12a3b935a4e046b445e96e954093852ccd0a"
    ]
  ],
  "src/jarvisai/settings/schema.py": [
    "91051ab6f910667cdd7efc91e21fdc4c114a73f6816fa1ca3a7d045320441e19",
    [
      "4c063be4b5f8aaa508b9bf3a5ec4bc6357d972b7d99ba30e1b1bc9d3fc8d4196",
      "7046e127b607a6803a398863f826f5862728d43135bd5251d4fd2eeed4e2792a",
      "5575b7f8f271cb670e093dbc2bc91ebd974d5a00e4ac77f6ea4ed0b3951400d6",
      "c66409c9138a2cdbb572957ee39c22f567162fc7ecd92f1132d33fcaf73f6e5d",
      "91051ab6f910667cdd7efc91e21fdc4c114a73f6816fa1ca3a7d045320441e19"
    ]
  ],
  "src/jarvisai/startup.py": [
    "74b08a8783220f9d1f80421acacf97250f86bb5613f625e5588746b1e2df95fe",
    [
      null
    ]
  ],
  "src/jarvisai/storage/history.py": [
    "41358106ef48c56f13af83ee9dce8621c9a7b11bdc7cde514771d239c2c384e7",
    [
      "94df865ce2e315534ffc1a8b270d881452c69ae0e13f376cc35e652f349b3158",
      "4e10d7e689cab128e770fe37e84e19eb4fbf7738da3930cc09b8c58a43cd7fee",
      "41358106ef48c56f13af83ee9dce8621c9a7b11bdc7cde514771d239c2c384e7"
    ]
  ],
  "src/jarvisai/subscription/features.py": [
    "7a9e7fcbfba5db64cf2cc12635e2c9a55583f3cb9ec7b7d84e06f7af8fe3e791",
    [
      "660bc3042395b49934ec06d51b85f314417757019f052bc17c24619ed58d50c1",
      "7a9e7fcbfba5db64cf2cc12635e2c9a55583f3cb9ec7b7d84e06f7af8fe3e791"
    ]
  ],
  "src/jarvisai/tools/builtin.py": [
    "97a043907e48e402f22534cde07cc0a146e5a713f594d14f2f023a8a4026a4d4",
    [
      "c7c41447bb2a131b66ff855a9c84f78836061248d83baa4c112a14763a52278e",
      "a13dbeff7690417964218642ffedb14698cc9716cd5d1c791918ec47123c6a51",
      "0017e220e84773fdbac113b7c43441608069098efcf6c8d6437842c185b3bc15",
      "db1b196fab6a25f257ac1b14c25ee5d21a49694003f17826a991a77019886ac8",
      "6942afc4f9cb9585832a09378b1db80ee13505c8c71f9160b9095779cd7476b0",
      "e130bc5c37fc6a619ae0dc70ad2d7a439de226097d38e837e2b89f7349c69e98",
      "97a043907e48e402f22534cde07cc0a146e5a713f594d14f2f023a8a4026a4d4"
    ]
  ],
  "src/jarvisai/tools/catalog.py": [
    "1f630cb549b51eb6737e07cc8daeed801680979dd3328ed9ece1a2c15cd18815",
    [
      "60880f8ecd75c6705cde71b956027cd3b87c693412dad05ca95fe116700f2b5d",
      "a9853a53512862094a335b32068e744fff38dd204030fa37378e84bfbdf7405c",
      "98a63d89bf30fb4b1f8bbf62547921420adefb983b82a8ad364748dec89f837a",
      "78dd88ebe263b80be084413372636cab9919ea99bc8fe7b7779de5d8e0dfaa5a",
      "1f630cb549b51eb6737e07cc8daeed801680979dd3328ed9ece1a2c15cd18815"
    ]
  ],
  "src/jarvisai/tools/desktop_media.py": [
    "b9a5aebdc657989cbc670ad0cf8ad28a1950d91381b2dd95449fda991648cab1",
    [
      "88bd9450fe6f537c202f068046229cf0e32e5b225c822880622d5743a543ce07",
      "b9a5aebdc657989cbc670ad0cf8ad28a1950d91381b2dd95449fda991648cab1"
    ]
  ],
  "src/jarvisai/tools/text_files.py": [
    "844688e63855f34317302eb9adc46dc5721ee997d00c82017a33c2295b446015",
    [
      null,
      "844688e63855f34317302eb9adc46dc5721ee997d00c82017a33c2295b446015"
    ]
  ],
  "src/jarvisai/tools/timers.py": [
    "22e4c7698e32465febb13ba8c485d62724e7f4468206c5ea9ee09ec42e5ee4f4",
    [
      null,
      "fb994165bd801aeca2cdcab9c7f2d791321efab6566bda1fcd74e39bbecd82e6",
      "22e4c7698e32465febb13ba8c485d62724e7f4468206c5ea9ee09ec42e5ee4f4"
    ]
  ],
  "src/jarvisai/ui/animations/background.py": [
    "44fca8a76eabaf269dd5ffc91311898ea4fe76c635712a29b51bb019906a7122",
    [
      "def066506c6ed2b0336eb67d59c322c319da4118dff9e2188e1c2d5e9b540be3",
      "45c4fa32e98f21900d0a2c3c99080a68d58fb18b5361abee47d1325a4b2cd687",
      "44fca8a76eabaf269dd5ffc91311898ea4fe76c635712a29b51bb019906a7122"
    ]
  ],
  "src/jarvisai/ui/animations/sphere_widget.py": [
    "ac44fb50e61a4ae6e70fefebb009f5f2ed35fa7e755756b6cd5e2ad9fa4d5096",
    [
      "43bc1dd7599dd0b090b63297e89d58e838a4f5cc0e5b569dac3b8b245c3dda68",
      "ac44fb50e61a4ae6e70fefebb009f5f2ed35fa7e755756b6cd5e2ad9fa4d5096"
    ]
  ],
  "src/jarvisai/ui/assistant_api.py": [
    "83c7be183b7a781455f9443f092507cb777146a3e58957ef2d2803f66f30ae92",
    [
      "16d7cda826cd41fc134d05559cffa109eb5a67f8d2adaab10b225b0d84237dfb",
      "83c7be183b7a781455f9443f092507cb777146a3e58957ef2d2803f66f30ae92"
    ]
  ],
  "src/jarvisai/ui/bottom_bar.py": [
    "3741299add6ac8e3f511f89de1ea009560fba27bea5fb362daf060714e7c2f03",
    [
      "cb4d0600080c1aed09b7a782e581b13ba260579b407b0ae266bab1300dddcbf0",
      "3741299add6ac8e3f511f89de1ea009560fba27bea5fb362daf060714e7c2f03"
    ]
  ],
  "src/jarvisai/ui/chat_image.py": [
    "ab84a63040b4683ca85f2acb38b877d37be1a1b91ed0291715d2052d64056a61",
    [
      null,
      "d5e6560fa027532540d7d20e599d36d1d2103a445b6ae8ffa07b44892016304f",
      "ad2a4ffc893eb2bba71a060fafb171acdc0ae3828a90cabf7f85767831b35522",
      "ab84a63040b4683ca85f2acb38b877d37be1a1b91ed0291715d2052d64056a61"
    ]
  ],
  "src/jarvisai/ui/custom_theme_editor.py": [
    "a669579b036ec1821db6f558e9080d80c3c6a47542870bc37acaaa7075773d19",
    [
      null,
      "f3516d8c5039e0660b169e07a3e994608077eb99bfa73187be40e83434c46ebb",
      "a669579b036ec1821db6f558e9080d80c3c6a47542870bc37acaaa7075773d19"
    ]
  ],
  "src/jarvisai/ui/main_window.py": [
    "d79dcdcd2d8f9adf552c71ae03099fdaf9f9512df211ef24c937a67ca8d6b774",
    [
      "fa58ca4345d9e7a2a33682b8969df6c1ba1b33ed7efc00852474bda17333e719",
      "e61efec7c90aad7b1e0b781cd55c74fa47700cb7a71a3903376c4faabce51bc0",
      "00ba564efc137bb28170b0f2f0da180389ab5af847ba7465c3f0b3b6933a2d3f",
      "0cbd17e15795fa9c1c1eca699391d3a2bec6ad0b0f12908cd000d5a1c3582b5d",
      "cdff9f2ff8dbfddd2b21cfb393ff493c92cdcfbc5a97e9f4a4ac187d93df5a42",
      "d79dcdcd2d8f9adf552c71ae03099fdaf9f9512df211ef24c937a67ca8d6b774"
    ]
  ],
  "src/jarvisai/ui/pages/chat_page.py": [
    "aec36805e45133bf6bbb2ad820561ba26d8ef5ba1af0e543b785021363b84e63",
    [
      "208026434203bf5f8b1cf0d5a8c67bee9c28f0c01d239beb028c7365050c4570",
      "8472d66cc061dcfe91bb2d8115cceb7fc30542e59ab204c755c8a89d6f83203b",
      "593122a94d6020c0f617fbf09fd1c75075c7acb791d3acb52f39dca1f00b059d",
      "61852fa54e2cdf105d7a681b9f0612940ffeb5f909bc229e6d93c89ba3e84afe",
      "d263054b1457fc3e5beca9a2071998cda86b99a63771db4c9fee0ab08fa7cab2",
      "aec36805e45133bf6bbb2ad820561ba26d8ef5ba1af0e543b785021363b84e63"
    ]
  ],
  "src/jarvisai/ui/pages/home.py": [
    "41e0b4ac7065258f5e748a16787a95e2c4e7546530cec2b511bd98b906a3fb4b",
    [
      "ec571f4cb7a6e4d739f2ab02bedddfcd603e7f7f96613e704e5dde8caf1d49a9",
      "41e0b4ac7065258f5e748a16787a95e2c4e7546530cec2b511bd98b906a3fb4b"
    ]
  ],
  "src/jarvisai/ui/pages/jarvis_chat_page.py": [
    "fb1c029c1edf0a32273743b98a075e8b9939c0fb76954900756c7438b10caa48",
    [
      "10150f7e3401e998ab3ae5e1c6fc1ed9320ce1f042621df58a5f9f70193313a4",
      "1bc74489b896870cf8975625433da7319f52eee08f3492860445984accd5a392",
      "fb1c029c1edf0a32273743b98a075e8b9939c0fb76954900756c7438b10caa48"
    ]
  ],
  "src/jarvisai/ui/pages/settings_page.py": [
    "8a17f223e52aef631042c1439ae006233deeb6e1dd0d290b640f9b43e341993f",
    [
      "8ae77970ca7fc0e92028c68012d10daf99f184e4153f8e664da31771bbebe171",
      "a451086352cf2dd34abfc2a1550b25269b3236f6bc5db155171595f5a2968b7d",
      "9b0f575e87b08b6968aa129d8629b87d518ca9f23a1bd3aa938861deffe48289",
      "082bb14dec1fe4b9c71d4bdbd065d19722194fc43ce4c192dfe8e31fc0cb94b2",
      "e723378956e24d28b91c651b8a7962f14b134b9eab1c8bd4ebbaced58102ee6d",
      "54b036b3e7c1b46bf38c182b5606ba289b005ddeb17cd2c4f3716a3540c2c7d1",
      "96bacf786991d56153fb49c2b80c3f53c44e8d7781d4383bdcab314f02cef8e2",
      "8a17f223e52aef631042c1439ae006233deeb6e1dd0d290b640f9b43e341993f"
    ]
  ],
  "src/jarvisai/ui/pages/subscription_page.py": [
    "45b8b54581318474ec7a01acec3a6f8e8a6ebcdd1aaaecda138fb5b7adf747d8",
    [
      "d57cba46ce7244d46cab3ceeb64c4ce37baea2e2634a3b1f5533e8a7c2d093f6",
      "751100d84460efa28afc0264553cc649e0506c9ee94ea6413c97866eaf329864",
      "45b8b54581318474ec7a01acec3a6f8e8a6ebcdd1aaaecda138fb5b7adf747d8"
    ]
  ],
  "src/jarvisai/ui/setup_dialog.py": [
    "679066ea364aac7cfdb000013917eac623a7e535c3482137436eb233b49cd495",
    [
      null,
      "6c40334aa570b5a296288b99ab1e0702eb9726f3eb64acf0bd91ffca688b26d6",
      "679066ea364aac7cfdb000013917eac623a7e535c3482137436eb233b49cd495"
    ]
  ],
  "src/jarvisai/ui/sidebar.py": [
    "2b977878fac10808b6919605ead0b06482b8d8145502fc34b21a8f2de870c34e",
    [
      "5e1153ca690e112bf7d0a747591710d2d06120e7348fe6d7c6821d53f76857b4",
      "2b977878fac10808b6919605ead0b06482b8d8145502fc34b21a8f2de870c34e"
    ]
  ],
  "src/jarvisai/ui/theme.py": [
    "8b1c2b065062524779317138209ca2d121f5d0f7dc202e5040f95a7948860eeb",
    [
      "b57658434e0737dd891a47dbdd18ea2b36a25f09227298b8cd04e75b7dc4715a",
      "c5f61035deaee5874a408abbf0697449ff35f89b5d9573691ea966c6a6b84c42",
      "eb2af2e05472ec1633ca1a78fc192f373a1f344b621b69e9e4de98eacc2f9076",
      "8b1c2b065062524779317138209ca2d121f5d0f7dc202e5040f95a7948860eeb"
    ]
  ],
  "src/jarvisai/ui/theme_color_dialog.py": [
    "d72b8ccc3165854bda6cd621e79f9f1835771e976aa6b8d6d605ba901e217bd4",
    [
      null,
      "d72b8ccc3165854bda6cd621e79f9f1835771e976aa6b8d6d605ba901e217bd4"
    ]
  ],
  "src/jarvisai/ui/voice_bridge.py": [
    "fa32b76aeeb41b3989ffd9211b5521e5599d9367a5fe3d1fc6ca349c177ad1ae",
    [
      "1d4d336321bba8d6cadbac26644ce3ae04cf4a17e1775a4e871ec17a3153fdb8",
      "fa32b76aeeb41b3989ffd9211b5521e5599d9367a5fe3d1fc6ca349c177ad1ae"
    ]
  ],
  "src/jarvisai/ui/voice_install_dialog.py": [
    "8ccc731cb66c5b45e87083c418e97046be6df020068bbe6486425d71a9878a42",
    [
      null,
      "8ccc731cb66c5b45e87083c418e97046be6df020068bbe6486425d71a9878a42"
    ]
  ],
  "src/jarvisai/ui_automation/browser_page.py": [
    "bd31063f4504cced88ff84b4e0c1afdd0eab2c18d0421db845ff3d0e88e4e4ee",
    [
      null,
      "bd31063f4504cced88ff84b4e0c1afdd0eab2c18d0421db845ff3d0e88e4e4ee"
    ]
  ],
  "src/jarvisai/ui_automation/integrations.py": [
    "e4a3de3090126c3733a1b64fdde2a39ed0bd280fb48c93fefbc05dc0815f5295",
    [
      "34b3884d2f5bf9ebd3627ea929fbeeb97855a1289cee300e3179d6ec710239f3",
      "d2666f33dd83d4e894faa090ccbb41ba38634d57f1bb3559c67b4326f078ab1d",
      "e4a3de3090126c3733a1b64fdde2a39ed0bd280fb48c93fefbc05dc0815f5295"
    ]
  ],
  "src/jarvisai/ui_automation/site_task.py": [
    "b8376fae2b1d3a243c5ba7db78a5032837dd69ea81b62538eb1927c3e02691d4",
    [
      null,
      "8f176dcd3db7a58ea2593de4f7a6b5b04b9e33bed5e8a08ce9d782c2cf9d963a",
      "3fbea67ffe4c5e39e0b96d310d987ea7b083ceff27367532d2230ec3641e152f",
      "f5d044549af3a1370c8a2089ea925a8d6cd95bf53697e1cb3dd583047ff1c914",
      "b8376fae2b1d3a243c5ba7db78a5032837dd69ea81b62538eb1927c3e02691d4"
    ]
  ],
  "src/jarvisai/ui_automation/windows.py": [
    "8389e6f913139574e1f5a3b4a4309fb7426c0768657d3df04d282f732a7be33c",
    [
      "15323ddca130783d463c8fbb80103fa993f20f6e8354a3756ad803e773d74286",
      "f7152f3a38e8875b6805fb2f0fc5132cb7e4d30abb8e464e2ea15def5b272c73",
      "8389e6f913139574e1f5a3b4a4309fb7426c0768657d3df04d282f732a7be33c"
    ]
  ],
  "src/jarvisai/voice/controller.py": [
    "775438da7057210a518c28269fe5d7e81a7fb96a64f1915861f1589d7a9362bf",
    [
      "851ae90dae86de6f82721bb4302eb9af32c9deb12c4e280fb540880787961663",
      "17747aa48ba815afc31396465bf1a98ce3ed207104945abe050e466ad882e84a",
      "c1fd826765d8d76f43f94099e0a356d8511d3526e8ec6874f197e050e1104ba4",
      "775438da7057210a518c28269fe5d7e81a7fb96a64f1915861f1589d7a9362bf"
    ]
  ],
  "src/jarvisai/voice/interrupt.py": [
    "8a852a6caf7ed1f4dd2e0e49ccdf8141275e0f97f3db85153c230920223dbc43",
    [
      null,
      "8a852a6caf7ed1f4dd2e0e49ccdf8141275e0f97f3db85153c230920223dbc43"
    ]
  ],
  "src/jarvisai/voice/neural.py": [
    "3235f12bb6fd5719f459c16f361630a3265456c179a111007551f13ce110bbe4",
    [
      "a4cdcfbe4b73a612466e59aa9f6a474ba6a830ef1fdc6bea52d1db17131bd0eb",
      "fa867282282407aef6c4104790d4ce3aa4f613955c4dccbc89e1dee7e28f1e45",
      "3235f12bb6fd5719f459c16f361630a3265456c179a111007551f13ce110bbe4"
    ]
  ],
  "src/jarvisai/voice/pipeline.py": [
    "29ce7ab7e0371d4f0d90a41c538634d170008796d74f9e65636791b498930371",
    [
      "b06bca76f535c99d8bddc2a45ee2323a5ddd30fa1c3559413ba619604852959f",
      "29ce7ab7e0371d4f0d90a41c538634d170008796d74f9e65636791b498930371"
    ]
  ],
  "src/jarvisai/voice/tts.py": [
    "e7ce8c4d85a1eb5c0c0bc82d4b354e09f53f5d35e9d1e65311d31f04d4044190",
    [
      "785c5a6dc474a40dda73fd73da13dfc95746ceac99e229fe311a39d0be2c09f6",
      "e7ce8c4d85a1eb5c0c0bc82d4b354e09f53f5d35e9d1e65311d31f04d4044190"
    ]
  ],
  "src/jarvisai/voice/worker.py": [
    "60a0d367ec7e6e3e854ac7759228116fe557c2b5df2467e0fcbefe4b57000fac",
    [
      "3ab2d7771abed868b60547dda4f97f77a5c725d8574f14ad7202604b45d0d91e",
      "60a0d367ec7e6e3e854ac7759228116fe557c2b5df2467e0fcbefe4b57000fac"
    ]
  ],
  "src/jarvisai/web_address.py": [
    "46de3521afb0f5a9ba4945ff5c82abc4e9ff663f6ef1fbd3f56d09404ffdc61a",
    [
      null,
      "46de3521afb0f5a9ba4945ff5c82abc4e9ff663f6ef1fbd3f56d09404ffdc61a"
    ]
  ],
  "src/jarvisai/workflows/limits.py": [
    "1c28dc244ceb5a7b09c6cd7c1d60295ba9eb93c05ea9a76ffe91bec822f28f1a",
    [
      "f98b4342d6c0a1e0d9627f7c961f90925ae6cf0f47b17ddd4cb541e20544b746",
      "0745e5d96a55b5baf7c1fd0cfa76181311e6b871576efa90824818c1d9052aff",
      "1c28dc244ceb5a7b09c6cd7c1d60295ba9eb93c05ea9a76ffe91bec822f28f1a"
    ]
  ],
  "src/jarvisai/workflows/preference_phrases.py": [
    "a05176e5780340c2da0c5dc5fd6cb8a0f7656401b0ea1525124a34acf1de35b6",
    [
      null,
      "a05176e5780340c2da0c5dc5fd6cb8a0f7656401b0ea1525124a34acf1de35b6"
    ]
  ],
  "src/jarvisai/workflows/service.py": [
    "0bdf336db33bc6ed73c3133ec1bc8bb299ebeba02cdcf8ed2facfaf945b2467e",
    [
      "e45a73278c70ef0a6a512ec0332c77afc8ef2432a489e5468a4dcb1e2c684217",
      "0bdf336db33bc6ed73c3133ec1bc8bb299ebeba02cdcf8ed2facfaf945b2467e"
    ]
  ],
  "src/jarvisai/workflows/store.py": [
    "ee0de4acadca48d4c6aa93388e550b8139bc46e2e525f59d5c6396b9546b598c",
    [
      "37201d1e373386c0305c421083241ce36e14ef4a64cd4e61d409ca8bdcaa5543",
      "ee0de4acadca48d4c6aa93388e550b8139bc46e2e525f59d5c6396b9546b598c"
    ]
  ],
  "tests/test_audio.py": [
    "a7f426b3d74d4b13a97b6d5fb859e30ebcdff3f75d4958a9e7e6519e0291111e",
    [
      "f611f055a96d662875e0736d9a56c7711dcbefa6228e08023b28b5a32d0306eb",
      "a7f426b3d74d4b13a97b6d5fb859e30ebcdff3f75d4958a9e7e6519e0291111e"
    ]
  ],
  "tests/test_dev_context_testing.py": [
    "e12dec1a6228cf5090094e77e80d19722e1bd82fc2e421245fce26f01cc3c970",
    [
      "63154916456a4a97fe6b9063c5039a8862acef8f9d0dbe74bf02ec4f0ac06b60",
      "73da5408bd03afbdd0f4039e4dd251ee581ed010744538ce9a36bd0d32ae9ae2",
      "e12dec1a6228cf5090094e77e80d19722e1bd82fc2e421245fce26f01cc3c970"
    ]
  ],
  "tests/test_rc59.py": [
    "17314a03912e6aa407bb1d62a218be2ee4a2f924471b649d67d3bf585737ccbc",
    [
      null,
      "0190b9f566cf2bbaada8026768f45d1b2061ac5a4f3430d3df2ebae43b47fff0",
      "f991fb7ddbd81a5409ab299885bf6c6a3a3e7b2e24757fa6609f0bc60eeb8a5c",
      "17314a03912e6aa407bb1d62a218be2ee4a2f924471b649d67d3bf585737ccbc"
    ]
  ],
  "tests/test_rc60_browser.py": [
    "9edae375a1e8997e6ca8152b509d2bda539cb093a8050dbcc41114083e291e4c",
    [
      null,
      "9edae375a1e8997e6ca8152b509d2bda539cb093a8050dbcc41114083e291e4c"
    ]
  ],
  "tests/test_rc61_custom_themes.py": [
    "a970239b96d82a665684b5402668b4eb9658bd0c57633d6ea9db0f4b25f83f20",
    [
      null,
      "a970239b96d82a665684b5402668b4eb9658bd0c57633d6ea9db0f4b25f83f20"
    ]
  ],
  "tests/test_rc63_interactions.py": [
    "d39e1626ea7c06dabca5e4a1c08f91a4efb9fa20aa53e2ecaa233e05c5664039",
    [
      null,
      "b3cc7596d5bb6d920b8fedf09edcb50e3975d3defc5f2205e0b77c4b87b7d636",
      "d39e1626ea7c06dabca5e4a1c08f91a4efb9fa20aa53e2ecaa233e05c5664039"
    ]
  ],
  "tests/test_rc66_startup.py": [
    "75f5e90d1f7886688f0242bb080d6def84bc763abd651614bbfbfe1352becec9",
    [
      null
    ]
  ],
  "tests/test_site_task.py": [
    "f87965d436789abab6179961f08b63de4d9ed33b001919cd152d510ae5d3f3c4",
    [
      null,
      "943614131207ea08e68d101fdacaee862016d13f9eba265eb2fb991808932b47",
      "7c9047fe33614d053fbd1d2a5476e798ff9955787b2b9ac0488b20a18f6d1a9c",
      "6534cb1f752f85210bbde90adac6cacdb4ff9e6b3095825eede9b728a691faaa",
      "e4354748c5486d8ade0bd1eac8dd024e94f536b765c7958b5494e379bf9a85fa",
      "f87965d436789abab6179961f08b63de4d9ed33b001919cd152d510ae5d3f3c4"
    ]
  ],
  "tests/test_stage64f_wake_activation.py": [
    "af5477676adf8b12fec3bb7dd5ead25d10ae71450e5b73a0fe714e3c25376ee3",
    [
      "5949c8594716a6e92283b6444139af9d73785a4feaa34f4917b815bf4f723355",
      "9d63b0f57443e76284e4f5281879b7480ad0c3d19d62a8e193f038ff87b228d6",
      "af5477676adf8b12fec3bb7dd5ead25d10ae71450e5b73a0fe714e3c25376ee3"
    ]
  ],
  "tests/test_stage64g_voice_flow.py": [
    "42bed78bbf28e4c25c681b87f79ab1119e05b9d12432c1c3d7e7cb48974210ad",
    [
      "4947f48b87730a7415489d0011e05553d0b240fcdb0a117afe3c919440ad29b6",
      "42bed78bbf28e4c25c681b87f79ab1119e05b9d12432c1c3d7e7cb48974210ad"
    ]
  ],
  "tests/test_stage66d_editor_limits.py": [
    "e3df17d78e13676418c285ba23c02bcc4bab7b3455fba8b981f6b4036e2354bd",
    [
      "77063ed64069fe8f34590f2b6894ebb97eb8893875a092c68d8bbe333ec156d0",
      "b6784aa4bdc2755f066f5f2f7bcfd65d113da034daae76def45a41370cb9718b",
      "e3df17d78e13676418c285ba23c02bcc4bab7b3455fba8b981f6b4036e2354bd"
    ]
  ],
  "tests/test_stage66d_rc10_hard_editor_quota.py": [
    "389bee6cca84adc3983e2ff6b2ef03e86cbb39c0bba072f8848b04a257bf4ee8",
    [
      "c556786b3d609e3d3020ad3242627807101847d49b8e7bc20460fe39a9c9633c",
      "c328d7a9c1e43a7236b66d5343785c61fc1bd350e7ddf5058af3f445009a2828",
      "389bee6cca84adc3983e2ff6b2ef03e86cbb39c0bba072f8848b04a257bf4ee8"
    ]
  ],
  "tests/test_stage66d_rc7_character_limits.py": [
    "ae41965c4867bcb48cb89e3eaee13e4b040e9b26d64bd2727d9d99ee827a228a",
    [
      "6db777fef7a306c245a64492f5f43f22f33e0bdf2a3f90bde1727558b1c1114e",
      "45e5f29771238b32f3b8e1dd47efbb2ad25910e681a2a0e36a8374a68a72a3d6",
      "ae41965c4867bcb48cb89e3eaee13e4b040e9b26d64bd2727d9d99ee827a228a"
    ]
  ],
  "tests/test_stage66d_rc8_pro_line_limits.py": [
    "f41570cd6b6c3ba8d42a55aa3d71286a15fdb9582498fd57cf899af451c6260e",
    [
      "fea879c6b6a3e1c25093f84065f52083a0af89365aff4bac73adfa65c6e5c632",
      "201c9d21c767e8ad09425bcdbc0b1e2f6d28389ab48c29e00cff53a315c6a14c",
      "f41570cd6b6c3ba8d42a55aa3d71286a15fdb9582498fd57cf899af451c6260e"
    ]
  ],
  "tests/test_stage66d_wait_and_launch.py": [
    "4f983644978f160bb1646dd92ae64d3ed3b1cf18172c9af0ece823eadcca1fa8",
    [
      "bab6dc0bf52f086f492cca6df469fccb49375ee0366c0963eed52f31ca973b37",
      "778b783a1f6d2fbfd3d1cb9364ee821226256f7552fa3ee82e1fa3af20cc59e6",
      "4f983644978f160bb1646dd92ae64d3ed3b1cf18172c9af0ece823eadcca1fa8"
    ]
  ],
  "tests/test_stage66e_ocr_and_conditions.py": [
    "ba20689af4391b7aebd85c0e88494f2c1a43d5d30378d19ef6ef30a2828cc3d6",
    [
      "94643fc42c3c5e32952f6a5bd9a8c1608f107bce76b99a1233022ab5aaa364bf",
      "c61dba57e295a3caccd2ec981d3b8dfdc4acba154e3ca7d0657548575945330c",
      "ba20689af4391b7aebd85c0e88494f2c1a43d5d30378d19ef6ef30a2828cc3d6"
    ]
  ],
  "tests/test_stage67b_functions.py": [
    "0c931349ac589335ac6199dc40fc308fad83c49e724cb0d9361fcbc12cfa3f5b",
    [
      null,
      "0c931349ac589335ac6199dc40fc308fad83c49e724cb0d9361fcbc12cfa3f5b"
    ]
  ],
  "tests/test_stage67b_ui.py": [
    "3068058acce49ccf842f811f27e8cfa91c28756101829ca81aae9d7a82dd7abb",
    [
      null,
      "8d2e46107858532589f88716b1c7568d5b6aee4023f8ad670863c91a75d9c287",
      "3068058acce49ccf842f811f27e8cfa91c28756101829ca81aae9d7a82dd7abb"
    ]
  ],
  "tests/test_subscription_preview.py": [
    "2df9b8fb0c45dda53971320901419427feee4a430d7ffdab02a4f18d27899393",
    [
      "0d19f632a519eacbc9bf13138c2596da748692247784c8d052c569496063ed4e",
      "2df9b8fb0c45dda53971320901419427feee4a430d7ffdab02a4f18d27899393"
    ]
  ],
  "tests/test_subscription_ui.py": [
    "d6df20e3e01df1c0e9ce0610d954a5eadcbd65ed0a17b75ee7801fd2b3383601",
    [
      "8e2ded547fa8656702de28e0c899572fa42af55f06d6a6a2bd81eac4674b5757",
      "d6df20e3e01df1c0e9ce0610d954a5eadcbd65ed0a17b75ee7801fd2b3383601"
    ]
  ],
  "tests/test_tool_catalog.py": [
    "bf4d7b4bbb9527ac1cd754c41a4f28c75c2b88b673b03fcd04150cf6f494971d",
    [
      "ee65bce8c366c978cf309b8c6d18ef779347a004239fa4073efce61d0a7c6623",
      "f36b39ba505a5db632ff7f5bdee2ade68e7941d77699b5210bc2ce73c2eb3af7",
      "3cb9ec6c0308eeccf086b25016fe9737c505836e941790f80e51149ec63fc839",
      "bf4d7b4bbb9527ac1cd754c41a4f28c75c2b88b673b03fcd04150cf6f494971d"
    ]
  ],
  "tests/test_ui_smoke.py": [
    "2d6dd15f1512a6463aab5207e596426f120ccc586a0ccc0f3595057379c8dbb2",
    [
      "967ea9f35ceb19f9d56060ffd8873dd691b6b0e32c4ab335ac9eadc56150b48b",
      "ded70d623768da519b95797c5df5c2c96fa1c0211b43b72e7b3c1bd2dda95f06",
      "c98331dd80483f538ec0a9444b05baba0221d41492cdefe802176c4cf9c92d38",
      "9ddc953d7cafde4d43c011301b9129f0a771bed3bf08addfe572deedbedafba7",
      "4130e0a75ae9faeb82912fca9a104a3ee01b4664407cc8bc12dd581a98b788ec",
      "2d6dd15f1512a6463aab5207e596426f120ccc586a0ccc0f3595057379c8dbb2"
    ]
  ],
  "tests/test_voice_core.py": [
    "a20241e791ff2686161fffddcba48981755eb2d36a0a4774b4c9abbd35a87751",
    [
      "6303ca54245df59c4e9726e9b40ed676e4bf7c37cb8b98cfd149ffdd466b56f5",
      "cea402ebfeff84ab621668225358c6e694ae4488e81eff38f2586b7c45617005",
      "a20241e791ff2686161fffddcba48981755eb2d36a0a4774b4c9abbd35a87751"
    ]
  ],
  "tests/test_voice_integration.py": [
    "2b8ddac35fc530edd386714412b506716b6470e2e772c1cc35029225be4b643f",
    [
      "c689dea3b533d2c297ca5bd1cd36a1139530f8d03e13a7d564a49ddb805ed05b",
      "2b8ddac35fc530edd386714412b506716b6470e2e772c1cc35029225be4b643f"
    ]
  ],
  "tests/test_workflows.py": [
    "d8b1b032880601935167787f9da4bf2d487a9f72b17437660ff3d3083edc0294",
    [
      "62cb38068d2c7aea76a6a8e3c27810a53cb168524d725c2e37319ca00444326d",
      "d8b1b032880601935167787f9da4bf2d487a9f72b17437660ff3d3083edc0294"
    ]
  ],
  "tests/test_workflows_ui.py": [
    "ed446a42ede423e801ee1ce1f91cb7a22dd254dc27100f6c5ae1df38885e89bd",
    [
      "07c241f22520b94aded190f8b7d5b5ec65224a118b0adbec8039a4fdcf1bc47e",
      "d86caea0986438b344871416cca26e4097f00d44407366dad854d4e82a61e91d",
      "f1aea621c6b2c7050a6472cecb44b65d32ede4d57f7bb0c928bc801d72407f44",
      "ed446a42ede423e801ee1ce1f91cb7a22dd254dc27100f6c5ae1df38885e89bd"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".rc66-", dir=target.parent)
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

    backup = project / "backups" / f"rc66-{uuid4().hex[:8]}"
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
    print(f"RC66 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
