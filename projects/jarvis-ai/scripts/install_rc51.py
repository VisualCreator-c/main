"""Apply the RC51 sounds, animation and GPU startup to an RC18–RC50 source installation."""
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
    "3de75f84ac8943daedeef56444ac9fb7a47b3447bf91869be4712bde999f5d8b",
    [
      "01f1fff8ec32601228d7b627d580e97e1946ac49995997ff11bfc2ce9b1997b6",
      "07fec4fa197b1b9df7673aa97da01fb77eee8335c0d765d1fce78af3103ecbe6",
      "0e5637e439b9354f5bc5d7c454a27f3dba0a242e22c9bdac92c00fa5c8f2d1fc",
      "36e04e7216a955c13ed5f7afd4cd25311a05f3721e957b38ed3129f6dec0abcb",
      "3f2e5aa3ea6b7865e96c67375761b39519376f3212a4bbdbeabf0af26ac172fe",
      "4191e07434d9380e49afe21df74db4b28166fa5dc4087267ac771c6c7eae44b2",
      "62630a62b514b6fd348325f1a06ede9c998b2bbe176b379ca8937224b743667c",
      "6baf04e1c78fa91aa1d646e2ee0e609f939f117c6d01934704e2542cf6f5bdc0",
      "6d77b56e16766794c4959f7c0dbcdd454ebcd7533a72136cc244a6444225a9ce",
      "76b2664e6b1ca9a1f58eef6f17f9abb0c96718973cbea7bb6622c6da8dd4f504",
      "8becc5227721338c1bf8664493216b4941ed91bee62197b06f1e0108c3594279",
      "9157088701a6bda0789d4e309379d41e26b7dd25731b1487631da3ef16fcb02c",
      "9807039aa62d6da4348b6cd8298a51c9a178d169abc0a2e30a64585fc119bed7",
      "b06d9aaafd426ddc05afa1821b033841205f5b4e45683916e15ddd7b02e59bc7",
      "b9db8eccbe5efa1b6a92b8020e11b8b127cd13dd843d00bda33d58e4516ec290",
      "baed43cebff5bfb555693157971ad62a76f4414855fbc43e3ecfd46462de0b0e",
      "be00e3d42e5afe94463fb054d08d6bc03e22b19dda0eac914fc17d9b35e5b8e8",
      "c48107466db6684294b88c2be3cc27cd37d0533daee441bd4ca7235067cd9d15",
      "c69db830654e7b8ebadc8a69676b36325699052e1a1af7a9fd2adf1c0578cc59",
      "d39f5f284aa96212aa7317d37b216eb0385a35ccb3b12bc7aaad63ada06ddfb2",
      "db8817e34b637c4d28588073ba9216c8f9c615c09eede4642398576c6f8602d3",
      "e1973f0e5ee4f2d960a1c3caaf91e844fe5647d30e7f4c1d033ea7b1abdf6613",
      "e253c116d4c0f4d4b8ee4565014e63a0368b7061ba76d1e152f3ee833107aa55",
      "b8af0161cfd9c01648bcc97200a3313cfa31e65d4125517bf80c9ea7d3af9f14",
      "7766869f327e1c1205ee1b34a35d2404a1894d350f648814b151327dd2752b1b",
      "e9fa61b66810af308de16fe306fc7c149f1031603713d24c047629aa10497db8",
      "70ca4ea27eeaa89be69cc02a4ce8bb7ec942210ea34dc77b4373eaac57f06485",
      "dcb5b880cb9df4c70bc0db596baa046a88ce6cefe14c00bbe2e08e1132d32317",
      "983a7678de68449b12ab6bd55808156d4865917441ecae78f632c6092ce43e09",
      "06cb22f527452ddc65ef7b18b9e2afc55e4d6d9db66144abfd7e7700c813a5f7",
      "7acdf8bd9c3c167a0c167f87a7d572df9e8f0f64c6ea72cdb10dd30db67cdd6f"
    ]
  ],
  "src/jarvisai/agent/nlu/slots.py": [
    "04eb1be0608a6a5fb71d0b13fe012c1943e6f7247e9cad4655567087196c8fd5",
    [
      "677a353824e0990cad8d84a5167cf2ea62aef5b6d0761134bf2ccac8c9c2bd7d"
    ]
  ],
  "src/jarvisai/app.py": [
    "987d15d5b94f81177fba5c898663388692946bc49f09918c1cf7243b460d4884",
    [
      "01f5a3258a1f20486a00ecdc3a948c255601e2134de1ce4edd5e6cb9348288a7",
      "2407465edf738a4455cb2524903671b2bcbaf84de76b67b91ad7e4099705a5ce",
      "2d7e197d588771055eb093d809b0e29cb61847f1f50599f4620a1dfa1bf359b1",
      "3086096b5b8758687a4d743c121f7f0942d6f5d963f3fff46ea9c4d9c80615ef",
      "35639b188d3525c77424b9548e2ecac7c4bb9be85d1618183e5a6c3822d0461d",
      "37ce0d218f33c1a309278522551b87d9c8e7d8fe2da55ecb4f5deae776ee7ee1",
      "3eb32c4de85bd7bc0cb4d1df000da1311f58228797f9e83e0a5449cedcf6573d",
      "547d606dc9cbe30fe86c014108447746c7629573e08366f6f81c1cef2996b670",
      "599f42c6172ff934a2a940471cedb43912ec412282e0ecb1e2aa116f5e70cd58",
      "60a0f8ba3f3ebbf37833a97491e287811bf4f64c38592b537c6ed8163e58da65",
      "7e390059f546f216c98159e41ca98c4e21679768119357ea0192b1bc9caeb4d1",
      "8de12c50d97a6972fa9733a31d21e01307edc432f1036cdeb8d8368cca24ec22",
      "9d573744847c8011c2d8282683675b27f9e7301aed1f4f38286ca3d553b49996",
      "b47883b926ddb9fe1eea915dd653aa97b38495f450df60afcb3948c9a2a40699",
      "b995b08ce6c2e2864967f966f25ab9984a5516d30cec0b0f906db6d92cf4d2c5",
      "c2353a065f952cf95b5a9f2b2d9abbdb631770bd337cf9d26c758ae6d384a87e",
      "c5dcd9960b9c63b4facd01edc7e9b144a4c309e2cd110cb9aa09838f91586bef",
      "c65d6326c4645400970db5a0954eb25ed9eb089940f8dd18389341eb912959a6",
      "cb8e50aef9d96962eafc22da37fbb8921e812de733317c7f784de8d067062591",
      "d6b88d0050aafec0a554ad0fb2f6f69472a099f6ffb3e0a6c617d09efdc125fa",
      "dbd7b313d3886d4514463bca6b1c18bee6c7c557d4128a05c2f818636f5e5817",
      "e3d9cf8f2bd466bea90862b7828454d8704f536a902c3cd4264ff24977db72df",
      "f14812a6337eeb7ff01d5a06768673720148a81b190d61904b12c2364b23a904",
      "f2885a30a2b856d8c62c8311160fe21788a651bc86dc0c622f78a57849a21f8c",
      "03115fe51c7c6d8d40b18574eaf5f3084ff2eeb04369082f025d4487c1c9a879",
      "95104e70411eea5b90ce7cf84f0adda07d63e7148cadf60a7537bd65c72debeb",
      "1c9f9850cb6a239312e1af03500a9b3c17e66f2d9d67ff1752fceb3a1e664ff0",
      "50025f067ed7e39b44b744cb37aec4cb23c419159f8b2f5ac3a3183e4812beac",
      "b53bb4aa161ec777da407504b42f241d5a4533d5ee149926b31666111ec54433",
      "3f0c916f737c99526139fa39148121dc179024930fbaf7306f1b97fb4ebe759a",
      "01adba64b5ef73e389dade8a2c0148de54b1ab0633a4fc00ecb2af4ff85d5fae",
      "bc96b5791aa55e4a48b9167dfb611b0db9d7f41fe51d895d8cd2a6ddd4f9d300"
    ]
  ],
  "src/jarvisai/core/types.py": [
    "cae9ab52ae7ffbc4acef4a3ddee9589fdf8c041a78d57982f3c040735f1da944",
    [
      "bfde5cdca50c1d4c1d62f4e3686cee772bacd9c4b46e04a462662495e42c6be8",
      "ddc80cabadaeca27ffe3ef56e5cb5aee49ace7ab32bce09a4783c51a2f88cb32"
    ]
  ],
  "src/jarvisai/tools/builtin.py": [
    "c7c41447bb2a131b66ff855a9c84f78836061248d83baa4c112a14763a52278e",
    [
      "57399002667911622facb187a7b99879d221498727403bc7c2487217d325099e",
      "592fd5cc82d5c7fee2d9c32d141a2f40478f513b849871796f096c82482b445d",
      "6a52d69856eb5e839864eed3c2fb962e26909706a679d0e8525a213c1f4f659b",
      "aba0c18daed16d59249ab41225aea954b984adf5d374f29aecc4304aaeafbcfb",
      "b1720a76b35439c7e1525f6ab91cd0e74a9bf95192d8b27cd633aa89fe5bd41c",
      "f1f0a9859d00eed87167a23793d4310b83869b0d2340e530119f0a49ae66a08b",
      "f6de0af541a875482b74e3ff2a82819ed75f75df31a83df737a5c7f6dee8acf4"
    ]
  ],
  "src/jarvisai/tools/catalog.py": [
    "31b31af2bf39815231cfd15f25a8120827ef7307d21bfd56e1956e251a80aedc",
    [
      "606ab6f5a4c24dbbf2031cae2a2500dffd516bcd859926c7e4688067f6b5b462",
      "8158c7b129c725481ceabf111907293fd570e00cffa598265f7129014cd6e078",
      "652c75d4702f82023ffd0aaf329d216fb7bc6d128160e0ee81a0b203fa101321"
    ]
  ],
  "src/jarvisai/ui/main_window.py": [
    "479ddec3199d5a7443e31e80b18531dcf372714ac8ad0a92060b1486d73a509a",
    [
      "04cdaff9c99d70da125ba90a0c5c60cfac709c2702ea3910cd23d55db1a3ffda",
      "4050402ee1e773a32ffcd766cb2560d02e5c261d00aa303b76ce3e4e1112100f",
      "447344c2738a0a84da7eec13742781c9bb5b73265fde3ea357a768b8ce46dd81",
      "585bbe0ad7bb5dd00052dcedb96b55adc7a46a775c7078748c83097671353e61",
      "6dd26dd8d796644de5f4c10cebfb97e7418a12e15b10d451eec365e5e7b182b4",
      "7eafb26490007274d05580a44f658b1dc1cfe8e5d1071d48b1290c125cbd5564",
      "9309544ef8377698145e98bdfb02acbf9879c8b843cf41fa6d073ca722e275a9",
      "cd26aac3c3aeb96e78e8d73eb1db7ed498add5d97e486d1841dd86395213dfef",
      "d4f63a7a291330a8310a0eb1a17a427ff4ab2035eb063bac460558bc1f9f2ecd",
      "fdfe307b4ed262fb76d1f38bdf4a9b1f10b17443b7056d2ff94eb948dbc5b887",
      "212f12909a68b29ca42281587ba75a64f4d679199a581aecd87e562f0831ef17",
      "0e330ab686ce56312ac1e517a52737824a88807981584fba85bdf070e4df6e38"
    ]
  ],
  "src/jarvisai/ui/pages/macros_page.py": [
    "65e33ff9674ee5486af263ee11a1bf8cf404eadf48ab46e6e752c25d83c962f0",
    [
      "0ce50f7fb2a09fa9b1b64e4d06d5cddb187ba6c27df46a66ea01cf204e8f21a1",
      "24f1a01407a46d0c1386121db28b7607f2db5e4b07f3d2249d1b99fad22efaf0",
      "2fe054ee8dc68db1e76da54654f166be14e73f8dc75d6d55276df6f3310de76c",
      "4d9daaa89f56f307dcf2ceb2c9bc017feb20d401707bf0c13948c78f5e314550",
      "5830004554c74576a1132687d06a951c57b8474809bedae4b3dac167b8342e23",
      "6d8c90ce297907bc40a4b0d4f48384685da53efe6a885a2b93c793836ae40bbc",
      "75db6be3c244e5e8bdd6534cbee399b7281aab0a3696e5c49ef7169aabc71d9c",
      "e8d3600263c4dd13c2ed1c91136d50fe585583d7516b9c2ba1b0a44a327e258d",
      "eda5c3ecd250257dfeeab7aff5edee5a4d5820596b28264fd38b01b80b6c31d1",
      "27adb3bb58927ef953b61a413ee216d17129c0c0920ff29f4a3272e86270ec4a",
      "96df7d9f680fbc735e3761ffbb3d962767954155e0da86ac2811a2c901af0137"
    ]
  ],
  "src/jarvisai/ui/pages/workflow_editor.py": [
    "3311e4802e65b7e89cffa9921bce4ffafb2fc2fc05fdfbc6f9d6ef54dc4d5f18",
    [
      "068fe60f83596fa30bca0881f1ed580c8ef1d12af8b015ef84907981f9cc0a00",
      "9eaeb9e2e18ae51818ed921112597b4a5c75c28eb073cc2a937d2a4f720ae74b",
      "a3b8caf4f57dc6402de0d7aa32f0fd5af9599342f974113e49ee69c4f03f50f6",
      "af267c987c1db4c77af36106c398fb659bf9990351bb09fa3bcc87c06ab5952e",
      "e8be72eba7b46c9dc536005904464ddf98afa6f33281b8b4f9082562b5a27ca5"
    ]
  ],
  "src/jarvisai/ui/pages/workspace_page.py": [
    "f01a997c3f584f2795eba4857d3b1899c4fb4af29f1ec54fbc55ce10d1876264",
    [
      "2af727a142418a223f0337ee3c3269db008ebe47c4110f1a2b3350f37111dc0a",
      "b5d95011f849118fbaa8ccd9d14dbf62b59de696e242c7e375c09727e3aba676",
      "d62cbb0c0662cead9e896355901d76d1fe30106a707d9fcb6a3997a6b82f0679",
      "814747fa2b213b654773d2bfe43d765fe5c094969c679f3d50c9d3ebe7688dd0"
    ]
  ],
  "src/jarvisai/ui/sidebar.py": [
    "5e1153ca690e112bf7d0a747591710d2d06120e7348fe6d7c6821d53f76857b4",
    [
      "4f2ee29ac767db9c447ff3aa72bb5afb83e32d09857a1d3b9767699b96973c09",
      "6075f54a04c438bdfa234f30c1b31b0d47e01d62b7bda7e65d6d2cd326ee9239",
      "88c8ee2ae856fc31548e6e688bcbb9b91597843f551b1b8e96c89d9af71bd5f3",
      "d828e9239aded064ad2456cc55b70f93e0fa1a497529071628d4f2db34afba7d"
    ]
  ],
  "src/jarvisai/ui/theme.py": [
    "b57658434e0737dd891a47dbdd18ea2b36a25f09227298b8cd04e75b7dc4715a",
    [
      "0ca62a66b5557a52babb2d40473508f10ab0ae6caea0d079b32ba08a50107ac7",
      "268c566c7968d60b9aa70a51f68f3d307fbb7c29f9b4dc70647d626fac6a7bf4",
      "2bb4208a648a4048b96c32867bbbe0c3e3267854ff4107f4d0578da687be08d4",
      "4850393c68201f9bf3187c780757aacbd845f23b99ff37fb8bb4bd9ba8ef4fce",
      "b5a08756e993260b552121799800a1e25bc44ba89481811a9c3767eb1426c558"
    ]
  ],
  "src/jarvisai/ui/title_bar.py": [
    "f7f4960a48f0121190295afbce90292797cf334dc6b5fbc4a0419cd62585de7c",
    [
      "2065c9a39041d615b7604f95ead82ddd9b7d27f0cc78ecdbc88debfc09d5b9c2",
      "42b45e2d0066ed0d2cc43d3e9823b8455f136017e464586c6cfb5cb4ec19d343",
      "85d5f347aa6a4f063715ad05248781e32516e6507af72a7c3bda4dcd53c9eb2a",
      "dad23bd11e351e02115bb6f229af3ea5f1c99cc30e1817fbe44b3727effcca02",
      "cd055c8dfaf01c9d80733f99d722f2a6721d1c9045c937d861bcfba090981c5d"
    ]
  ],
  "src/jarvisai/ui_automation/integrations.py": [
    "34b3884d2f5bf9ebd3627ea929fbeeb97855a1289cee300e3179d6ec710239f3",
    [
      "306a8b2638d92494ea596fabb832b08769c232b9df5f971a7ceb076aad9fd87f",
      "9118ca52cf5fe1781558d595b5f68e36d329dd41b4e7a008fca017cf9ad823b0",
      "d58a200656c957dd032c8e6e18b57df7070189eb1f1be5d94c89886cac69b42b",
      "1ad538ddf31927e9f6d955425e38aa29e42f41d74c0d1e1e0b5659b9c1afe811"
    ]
  ],
  "src/jarvisai/ui_automation/windows.py": [
    "15323ddca130783d463c8fbb80103fa993f20f6e8354a3756ad803e773d74286",
    [
      "0530326fc8e670ae262877e06fc7fbf60ec2202c3aa1e8eb60c119113d5f2bd2",
      "0d621e4af9faad6f12bfc7595b1219b8aed6a1f433b0a641c15cbe016831b28a",
      "38b02a4a272e9e23c7e7a4824ffe44eced2bf44d1ad66c7743083041ad60e9a7",
      "bc6835175fcc109ab2250c7e1106c34205076c303c144c4ea0d428305c1150a8",
      "c92bb7a3f73c8b5a2ed8b9e7aca7128a4f5d041433fa1c06bf967bae4924d1d9",
      "6247a7d9b879503be347267f8764c1d17cff04115445af5d049ed17fbba86db0"
    ]
  ],
  "src/jarvisai/winctl/api.py": [
    "f82f86aff566b7ea8ca94995812e6bb6a128d8e9f73a93afedc2d78e90aae5f2",
    [
      "bf8a852faed2c025ecde4c3df89cdd4794e5e858b8ad76b6a958bcac2fb1a19e"
    ]
  ],
  "src/jarvisai/winctl/manager.py": [
    "27149d6c5c5606413fdd344ad5bfd4f73d6d33245eb12e3fa6ca0bc4b6afd742",
    [
      "0631fdca44c2d946dc8c431c36db7593cbae37e6f87f9f920a7b7580326d592a",
      "ccf71a5c6cb185b3c3e4caabddb30083c495587a8d16a65a7ce058f047a097cd",
      "e17853fb295611927b429040eb8a433be3295bc38c2cbb52e05d18e2ce5089f9"
    ]
  ],
  "src/jarvisai/workflows/conditions.py": [
    "6306e23a4e5c37c45719425b7497b5dd0603351fe3ee152f08e75c5c5f952bfc",
    [
      "d73120c167501071d2919b4faf1ea00c1b6b4d9ae0de26e05305a31914c4e91e"
    ]
  ],
  "src/jarvisai/workflows/limits.py": [
    "f98b4342d6c0a1e0d9627f7c961f90925ae6cf0f47b17ddd4cb541e20544b746",
    [
      "301d85c3cb7c3a30facc76d6bc6b1cc81ae979ae50fca6a18d42814c5d3f9f4c",
      "6eb1a268b6b139b4218505fe17de8be00b3ff144b45e1c64358ca66ac27404c1"
    ]
  ],
  "src/jarvisai/workflows/service.py": [
    "e45a73278c70ef0a6a512ec0332c77afc8ef2432a489e5468a4dcb1e2c684217",
    [
      "91302a4f52c5ffa0e67dc69f5cc06931376c6bc54747c546b0d75e5e59a9458e",
      "e7afbd20d7e5c66724ba6dd5fd99996e6c526e85424505c0c4984e847e11d6fa",
      "ee25ddee943da6f254c3d9236f5b11145cc05ff7d105567b82f0be60558c695a",
      "7c84bded984eb07f6b8f47bba4ba7d2477bd5e7c88f9b67bb6daecec32c0f663"
    ]
  ],
  "src/jarvisai/workflows/store.py": [
    "37201d1e373386c0305c421083241ce36e14ef4a64cd4e61d409ca8bdcaa5543",
    [
      "11bf79ba43f43ed4c64e61a970256ad4b7323ee373d9b358e4f99918783627b5",
      "38a514ee3bf5a0688df15ed6fc2ee56198c56f18d5797ba9e01cfe8f7774b822",
      "79a946f5170fb37f0c0ff720b206e8897c98a97f6d974b2a9f883ea9d93e058a"
    ]
  ],
  "src/jarvisai/chat/conversation.py": [
    "47df8ba73c472a2d82ff63bf7e7047c1e3edb979f1d259f5e05c3019172b41f6",
    [
      "2d2d95260c33da491cfcc74741115000d1438ac6a7be03bc4729f289372688ba"
    ]
  ],
  "src/jarvisai/chat/local_models.py": [
    "9465d62318d0de72137222db4c3eece0ea3d33aa5e55607a41e01721717770f6",
    [
      "18dc8356e75ab20f73ef9e83e66c0f74182987c816dcbc145476ec47a870524a",
      "3c6a0672161ef1fe96237d63b75ad1c89e7f67d0745b531b0afb1084b2c5c599",
      "580f43387583f64665906fb5a388ff9365f4caf8bfbd30a7b00f94e528a0dc8f",
      "6b28b4c3628770df39d2ead8e032f5e55b8aba0c4814893dcdf06545d2e8d754",
      "819ac304483057795740de06e228c0010e2cede85d54a7ed46eafd16c70cfbec",
      "8c51f574b9fe291d910499db4eb3a7bf4f96b3965d1d16d3a71cc2bfcbe52595",
      "9eb8a17e28bf23bbc5552a87bd5857d63d75d4a7fab36d0e4a79da4d2b6435d5",
      "ad7bb8442d734478a8d8c1dc3c5060cd4752383a3e679df5e89d4cbb6dd1f8b9",
      "9f4983b8088538335357480d68731b7fcddb8a0c5e8966f44b54c612ad53a3f2",
      "f9272541c45d30001a96649f67ff5715113c236cfa9077ae3b5977173ea6e0d3",
      "bd095290aa011760901e0244e7f2747764e93dfce4b138520132dc68cda253f1"
    ]
  ],
  "src/jarvisai/storage/history.py": [
    "556fd84a1044f64086e59e8648cae628c9ca7be846cc26b1145174bd1e293be8",
    [
      "48c6012f9e13123a7c174ba54c5df6281f27541ca0cbd31a4fb0991bfcc7198a",
      "61526e5f5bdcd1c9dad8af0cce893df4debca717ba08d0d6cce43ea58b3ac718",
      "688873f765e83277cb2a0ab4f8bc6f6131a922be07a5dcc9b73b0f4b880dd828",
      "a72bb692f2705039a5cddda84ccc3800e42f2c72def4c0d2dd182a7136239cb3",
      "edcf4b111cd3ee2f4ef7ae9593d53b73a283dcd84292798b821193f4a5afae65"
    ]
  ],
  "src/jarvisai/ui/pages/chat_page.py": [
    "83e6689b1b0b8bcaf960c5357982d91564eb3c60b8d49f8bbf14f30d94cbd1e8",
    [
      "045d1fe0f9203e62588df945e43b93e6e46d2d3daaef408fc4c335313eec81f5",
      "088bdf561a3a65df339d66319148cfa485f95f88a3c09dc4e6becbd9aabff6dc",
      "22e7d110fc17c355143d8cd4d34eb0e61b5d90abc49b3571a49fc360e4ed7044",
      "2837dc87b7be247ae2e4a0fa46e04316a781ce42d09720214f059e16c2c0c8ac",
      "547d36def92dc48e92d44508463cdd36756770ba46d5a595cbe045601c2f5d1a",
      "6641b07dc293791dbbf753a225bb0e8c3caf976027fc08663fab2ee175a87962",
      "6c08fdec519ca22c0db6bdabe5717d6795cf2aaa7a9c5d16b963ee6fa2145a15",
      "cf3b1a9b70694ce6ecbd45a835efc9b714fab05370f5295bc25742c064b25774",
      "d9de2cd0e372ccfea34b08a17ef96b3d2cdb7136879b47ef4d3d7c476179be82",
      "e9e09c456db58eb470287bf6cce49e94c8837cf4ce9fe2ce83d7e9d6a6fa942b",
      "ea604a8ffe8a42dcd33fe701e9cd73b6be7736543b9e7f403a2682fa53ec8510",
      "f632ce1675a9dc493658bce1fc3fcfcc84b8eaed9ac513743d0194a42722a49d",
      "fe1da727d84702a8b3304484e461cda65db080aaf98632782083baa66ec37749",
      "21918b5768faceebf0d14fbec220c02543ecc67eb5ed062520241234a34b117f",
      "c58ff70423dc5d432f03d1be5396b4539fe02a8cac69caae3f158c926ac1d8fc"
    ]
  ],
  "tests/test_stage64c_ui.py": [
    "114f20f6d6b01ba2711d972e46059da858a4d73d2c4ac641e6bc57e1380f859f",
    [
      "9ad2b408538c5e2cd75ffa4e4496eff3088c9b9995e6e6ea7d8d3b0a25f30338"
    ]
  ],
  "src/jarvisai/chat/generation.py": [
    "ac95b76ef8208f0aebb5959eaa7f76f2b48cae43663b340f353106e89febf555",
    [
      "39f687a4bdd57789f21949e3c2e850616981f54975dc8e753a83550f07fba061",
      "919a8e3bbe8c0ba0bf3cec452d8353711d9e570ab5464ffa4d218e506d3aa689"
    ]
  ],
  "tests/test_stage64d_reliability.py": [
    "e4fdcb58f80ced70a1dcdb17f9196035ebb359ac92c0962f0602f230b87c4f89",
    [
      "8caed5d6421d8920bca0f89b6565b84a12472e278d90441db76757d8578815f8",
      "ec169d7657aa8306970e79c9783d4f8ebeb0c4934a17649dba77e2eead9eb8a9"
    ]
  ],
  "src/jarvisai/i18n/strings.py": [
    "ec01efd159ed56ae6bc6c32763519f4a9672d1e5d6bf7d30f4e1a543a6020441",
    [
      "3b879b8b040ecd9b66e0b92cc65d748641852cfdd02b34630f387d8ed2adec23",
      "4727a3ea2c7121a84a0e59288896e39fe2d74de4dce7dfa83c98bd7fe525aed5",
      "57c6c39fe4255a2f46e631f76d5895017211b509f2a8fdbf5476d0cb5de8fa16",
      "5d05763b828c8c3f15838e950ad2177ab5cdf0fe948bbb2d91adae99ff3cf114",
      "78053ea4c7dd3b37b23b4b31937fefa84c72276cf673a021afc419f28135d23b",
      "90c17363a584e80bef32f5e8b9410116b3988d663d0467793d0aed6c3be88090",
      "b20e61718d49bd22986754a4831d33d8f5defd8aa4011c850007c1699f5ba668",
      "c440072e90d243f1f0383b18ee942df79321befa3cb6201d1c35badbf5384849",
      "c8fca9de682913f956865917a16bc951cb5e983bb63a67e8b0bec6e4d6ab884a",
      "d91a3b02a04adf9a02f8628752cdc50102153192341cada34cdc7230994a0242",
      "7391a1369985f2988d4f71cb9afcf415bd1c0230f0364129dd8fcffbb6a0ef76",
      "6f74942947308459e9906c4e4caaa928f8fef4ab75218f9228048ebc73970f93"
    ]
  ],
  "tests/test_stage64g_ui_workspace.py": [
    "8a69f770b944ccdb7f4678efc9215ba694d9cd9522f2fd4b270c863ec1f9035a",
    [
      "2f6adc0d44d759d5e1a6d899db8adf9b18ee02af9588be8c503853cf8bdb2028",
      "77421abd4092a3c8d334bd2090cf976486efd573818bf0d7a3b51129cd466118"
    ]
  ],
  "tests/test_subscription_ui.py": [
    "88803a80b1457a03c64e67866f104149ebf1f8a11d8c2d0d902c92a766bf227c",
    [
      "88633a895d86b1d9c11ae935147eb2c27fdfcb9f1b2642fd595917c03934837b"
    ]
  ],
  "tests/test_workflows_ui.py": [
    "07c241f22520b94aded190f8b7d5b5ec65224a118b0adbec8039a4fdcf1bc47e",
    [
      "6c9da3c5fabd2e139274d7c28d919946a80ac2215b8343ca4abc9c5e42f30215"
    ]
  ],
  "tests/test_stage66d_saved_workflow_chat_markdown.py": [
    "4d325805eb1ddb57e153a64391a9c8c2414bef63072572661ac0fe676ef50bf3",
    [
      "735f619407dff8077cb2c7a8ca34e0da669faba03d0f1e810276f6eed4298617"
    ]
  ],
  "tests/test_stage66d_voice_conditions_markdown.py": [
    "d3496f2862e083549ba41b3d44222039a931fb4431614ea6176c4aefdd055f6a",
    [
      "2827414df4abf7de23e3fd3cce724f0518f01c0504b6440ee2b1ba47ca7b2889",
      "a871cc7e45fbf0a081ee27f6631bf7cf5bfc7fb131b6d9ea48c9b741c4f76a76"
    ]
  ],
  "src/jarvisai/ui/animations/background.py": [
    "def066506c6ed2b0336eb67d59c322c319da4118dff9e2188e1c2d5e9b540be3",
    [
      "0bc51d368e1754475890acc3660d1987201356b361099a4b5c7608b5c65ed47a",
      "3c5e3a3c17776555b4cf67b5e707270fb3613fda025806b0d1060ea416076d95",
      "72e78991627dd254faaae84c4ae50738df1d435b894813d9f3bdbdd142715366",
      "fd58d4f9e7fc0af9587e49fd7233ba83164313670d43dfc9fed929561ca5eef3",
      "a336ea27b6cf4b1f34cc51294c43cae53c3b824d570c80df966287dca65c28ce"
    ]
  ],
  "src/jarvisai/ui/pages/home.py": [
    "ec571f4cb7a6e4d739f2ab02bedddfcd603e7f7f96613e704e5dde8caf1d49a9",
    [
      "34a179c0ba5708cd656e3027e84a0fc7ee7043b5a48a81b4625483f76f4b5a51",
      "8257c949e423bf8b1506df5f15ede1b8a4782c750822f6c00f5f161caa2ad4ec",
      "a480a8a0b3d057ad03550f88999586be4650a9885ae24c8d6ec21f905fc357e9"
    ]
  ],
  "src/jarvisai/ui/pages/jarvis_chat_page.py": [
    "10150f7e3401e998ab3ae5e1c6fc1ed9320ce1f042621df58a5f9f70193313a4",
    [
      "137a8742ccfe3cd4a322f8eb67487c552c079b0ebfd0e3425d68bebf4777dd5f",
      "d9860944d0104586f07dfb2d8b78a21ebcc4563797821fb0074f37cb6cbed5d7",
      "e62ef2015442cc4ca1f3f3025c9b7c5c3e907a2f74cc6ca513a25762a4b5d42e"
    ]
  ],
  "src/jarvisai/ui/pages/settings_page.py": [
    "577c0985386bd1dfe71b4e70e24490aede37641b6447b9f3cc0e34c1c9448586",
    [
      "32d4a9fdfb2c3e885e91a448b02f6b9baf3e146fb450ca0fc532bd699efb003b",
      "57bc971f2d1b6cfa3eb37b01da2fefd607510c0b71356d753185d48dd6b8e7e9",
      "7d069097a5360b9ca8a50c166cb9875f6e0bb87f6a03ac5ead3a8b17da9c6bb1",
      "807c4ca76388100a3add9fec52e950b192f470e39f7d2d3109b5deaab1262f3c",
      "870fb8bb881f7fedacdc9a3237380d3ec9f808f8bf55fd6786510d1e2644b62c",
      "a251a4316b916d036ec62e35ad25a6cd9af3c341409d8665f5129a86fbe9e4e7",
      "a402d19eb81d09fb858936d6daa7e10024f7e03f568f23fc28106bcfad417691",
      "c7057ab9f7e82e1004f030276ba81b7c4e2121c75086bb70760f03279d41fc13",
      "ee675b933f2ecb719134a69725a3be49621675cb697300243f361083b01ed551",
      "f65068f20330d83d41bd535373688ca6873c70481ad348aacb9bd4f03ffc4c58",
      "1875a9136636ff089ad9b90ea9af1a8298eeec3f3823171aa638e0f6cac90ed3",
      "47fecd02b9472eedacd844900047a5f4a46546afe5cca769882b2370a953183e",
      "0b25b191b4a6452f916806ded40258d3b686fccef661cab925c62e1b594d783e",
      "1fa75908dde43f41392af795ec0a20013c0d621bad61632d51fbcccd0ea611d4"
    ]
  ],
  "src/jarvisai/ui/pages/subscription_page.py": [
    "8df629a6539dc7c8f86e733cd796391807d05072b7b3e06299ec89f69362aeb9",
    [
      "067c81e64f39132db076f4bdd9fa89e7dc6cb122ab734d28071a714f0bcb6f41",
      "49e3365db9a646f68de9eab767ae8a7f06e16ac819016c3263a699c611bdf3e4",
      "69d64df223e736ca9e7c70ae8fe64ba9844811dc3d9706078366847811b3689e",
      "edb4d8db735c754caf4f1e56dd8d3c2643e0971aa36ad4327460c73b8db6acb7"
    ]
  ],
  "src/jarvisai/ui/widgets.py": [
    "3b7b5f0f0e137fe3cbb96f6b73ed6c78d4745d960e2a69b19b07bc029d0a45e5",
    [
      "9b66b1aa9ce6336030747175b5d282d83573fd4b7edf85695917c27b45302bb3",
      "9ccaa65eb6306cc9cbf7134a86a53b5f265fc034128c406888d0395c451a2a54",
      "eff4b9eb2b07c044f7f3002142d34e9921f45750b13a0dd6daec4911962f6b08",
      "2e85041f823e025cd102f8f9f862d0b509a853b553bdb40f4f3e7a4039ad737b"
    ]
  ],
  "tests/test_ui_smoke.py": [
    "a60d232441d432dd71de64b6c558f3fd3493aedf2290c8dabf74c86d10a0380d",
    [
      "14dbfc92e90ece4919ab6a5a8e00f8a4cbabdba0c78132261d14c4e9c89d9941",
      "2e1ebc5ea118172eddfc2ad6a2b6807e415f4bac057990f1f356b6070f5cd7cf",
      "40864b95fbfc67987d2b62aa6ffb1b64cdfeae5edb5ca327a8725a786e305e78",
      "bef064b40b7338d6b09040b17369d44da901c4a65330ad79df7c7082cdf0641d",
      "c16885106132c76e83141e01aa76f2aa183cbd24d264305c3e994689ca9f1d90",
      "e10556c29872f30742d2823b665bfce3790e0d0e9038432a5908c28e036b90c3",
      "e7617a6d8d0e559cc521a96b29bac35f386cbf5b944406f82c573e10ab43c370",
      "8eafb9bb604ca5926a50f9abb951d6c0cbc93cd92a46edf4c4b1a03fb9382852",
      "bd043ca1aee5f027aea13dd03284bf63600e178cb6b5aabd96d0dcb4f10896df",
      "b7592cf074342f6f741bdf1dff92f736bfe18ed0327a7750d95ec299a0e4a62b"
    ]
  ],
  "src/jarvisai/settings/schema.py": [
    "7b69af137541125dd3b0c9c81e891ca94715eb020649b35901fe11f6114aee4a",
    [
      "3b8e184447b50ea1fe137074942c254a26d89d8d2b768b6b22e4d21e3d08aa97",
      "7cc3b2841912e801fd3c96fc1517166f1adde716408ff027a9ed6f1dd92c2feb",
      "ac3fa9f6edc10dadbd24d5de11156a508670a8e9ffcba89857a864aa910fbd9f",
      "ea91a3b51cfd3255c7f3246f0d8e36834a1a375a634eea4b0af2909ad30399f7",
      "874c8abc56dde99d11c06ce357ffb4ef83c3f5ec3d1b2c516e475d301eba78b1"
    ]
  ],
  "src/jarvisai/ui/bottom_bar.py": [
    "cb4d0600080c1aed09b7a782e581b13ba260579b407b0ae266bab1300dddcbf0",
    [
      "ac514e85981d79f99277bb82a7f014aab818c3c40f5062b4f5564525a56cf9fc"
    ]
  ],
  "src/jarvisai/ui/dialogs.py": [
    "8f762565952b5e154b2edb80e741a05fdfd661ef6eb51009a0623a97fa607741",
    [
      "91b98b6483cf2739c3cc297e749b5572bf4002cbff93b68dd04ac2a75b87dbb4",
      "35da674401a599a57029532697f599734dc9ac93717e0e794606d70984e9c4ec"
    ]
  ],
  "src/jarvisai/ui/pages/chat_placeholder.py": [
    "3c37b49be860619e3d0c3f6cd73c2c1616a2333d6b3ba125a06be2278cd0761e",
    [
      "6c108d35f42521050005fae79fec45353139a87aff7a1bdeb55a131ee9f89e93"
    ]
  ],
  "src/jarvisai/ui/pages/dev_context_card.py": [
    "527b23303f313c50101aaa73994db61dfceedb42b466da702fad421c77022d9e",
    [
      "36f757d484bc7491bd652b8af794a9fb1e9275ab8c1f37e19fe010cbd09eb49c",
      "45a812e0a5df76e30f77fc348e09d1ec00f7c07704f1cfa077f06b2598953736",
      "fa5b6741c4d0746f9bf9f34d5deeb5ca9a4a7542062c2a7048f7bda4f8a1a28e"
    ]
  ],
  "src/jarvisai/ui/pages/exec_card.py": [
    "336e30321d8d8205d463b8bcc1f7b12af3ab3bd55eb4a4457549aab81a2d8e29",
    [
      "508276bf1278f9ce3f46fa0e9783230f236bd46d1944372461b88c7c758eac2d",
      "b873f0ea409d0358fa764ef2f97ef77441880684730c64e2619631993e029746"
    ]
  ],
  "src/jarvisai/ui/resource_panel.py": [
    "707e062624f9d0c8641450a16d30b87f21d0c2bcc70c3be15475da021b1c051c",
    [
      "23bec82e3b6e9a21ee71988bc250114c82f94c5c5112a1ed397438b957de12a4",
      "55da746970207e30769855f79ec99596102bea2c6576e162d1ac0001ca104dd4"
    ]
  ],
  "THIRD_PARTY_LICENSES.md": [
    "09d1d1f63234b64335d65df56efceebb61db2ac30add6f9dbeebbf32228ce997",
    [
      "420521e6295d078c9144648a1b472fbebcd746f7864905ca52d310d44b6db752",
      "4a7a70d7a0cac3829627ef54983136297087f466c599578a1f758a6f1ae34a3f",
      "582104ae984dbeed8c2cafb3e02913232f22e3707df5a465ccd0c9ea005043d3",
      "3d6344af0e0cad190a099f4e988d4202698ecf638f61759fd6505e2502b6009f",
      "7150616451900aa783a506c9b35b65a5ae4aa07c8725d5be551141609ae75232"
    ]
  ],
  "src/jarvisai/ui/animations/sphere_widget.py": [
    "43bc1dd7599dd0b090b63297e89d58e838a4f5cc0e5b569dac3b8b245c3dda68",
    [
      "9b0ebce750408b36a07f2d62ee983ae0bd610c850a42088a323d0e6f0af9fb5f",
      "ddb1659257237636adca96df29b1e54d4824dce4fa24d144883483eff664492e"
    ]
  ],
  "tests/test_stage64h_progress_install_thinking.py": [
    "2a60c3f729716f54b2b79b92558093487c7c37ef5babd0b7595a3e305f2d1ebf",
    [
      "0176889f8bca3438465db1af6a0a5f661f10d06a4f93115135353b88d480d787",
      "3678faaebec74fcf10a7792ffd99729763ab7c75f53f56cd2d2cea9d7061a260"
    ]
  ],
  "tests/test_stage61_local_models_power.py": [
    "4f89bcfc31eb14e5470fdeb9cd21062de20fde7bbf9c02547880b9c60d33ee55",
    [
      "35d5f2aa1d28eeb09880bd8dd10cdc67874e84dd1a09d62806db950b4552a448"
    ]
  ],
  "tests/test_workflows.py": [
    "62cb38068d2c7aea76a6a8e3c27810a53cb168524d725c2e37319ca00444326d",
    [
      "4fcb09193582b68f7f622fc45c279a88f913b18ed78d45f4754d905ee5092254"
    ]
  ],
  "src/jarvisai/settings/paths.py": [
    "5daf2ddfb8bb72a74424d73d95feb8981fca88a3ae431efebb1e008e935041c7",
    [
      "137ff912375f506946ae0e06b4beab0fd6c9aa1b5f736983e8872d049479f94c"
    ]
  ],
  "docs/DEVELOPER_CONTEXT_TESTING.md": [
    "1ba249655ee5c1fbeb5685847b5d36fa0808d2f516f5bd20ee90c52869b7c89f",
    [
      "3ef969df07340f9bbc933dcf59047e42f7fcaebeb0f2a58b79cd2f05432087c0"
    ]
  ],
  "src/jarvisai/context_testing/planner.py": [
    "ebb2486edf975bec7b5b0f43e91332f6ea6ffbe83c14f12eccfcaecdaaa47303",
    [
      "82b270603cdbeb22a08ea0cb9851b87c3bf76e7d77de50bd6750a1f189771848"
    ]
  ],
  "src/jarvisai/context_testing/service.py": [
    "3e087c445084d8fd3fb120a655da7562f69e62dc8f8acfabe5b4f79194b80d92",
    [
      "f1adb7b4b54f968cc4f3b29e875e4ac89e82434ce39ca81ea18376e7414341dd",
      "0740c8aaff54930da778fe3e5e791fbb3d8db87639d9b335ef03cc0cc0b738c5"
    ]
  ],
  "tests/test_dev_context_testing.py": [
    "8c73c5bb7a5cd68806da639c547bd30cc524d104727c2b4ab81f430519d4ddf7",
    [
      "3273219ec004f26c381fdaf6c55c5b6d8254c743218f9aebad6b6fd3330153ad"
    ]
  ],
  "src/jarvisai/voice/controller.py": [
    "851ae90dae86de6f82721bb4302eb9af32c9deb12c4e280fb540880787961663",
    [
      "86b2323928486824c8089d909d204d1594c8e22fa7eb007ee6019fa515edbdf5",
      "96cc35649b470ec08dff3667b6c792a1c2224d4482fed9d11c5e5c1296118560",
      "ded5cbf124cb42e4c48e95d7313588550842ba386d0e1f62d2325ff0b616e9b0"
    ]
  ],
  "src/jarvisai/voice/tts.py": [
    "785c5a6dc474a40dda73fd73da13dfc95746ceac99e229fe311a39d0be2c09f6",
    [
      "296c4444c01c854942958ec87734b15918015ac919621e2d3bb7029b039ebb65",
      "2e68ee9bd40dac5a3123190705b0b5a464aeeb57b28360a73ace0c00a7a03e4a",
      "892c92ebfad764b5d01c1d7d3676eb406987a47a498bcbb52b14a7d30c8b9a52",
      "28c8faef94e4394007928b44cf940e84b6b213e05b84be9b477e8fab41ba9edf",
      "5a547fc387b6bafb2ae5e28165f9230911f829502b4d93afd9114218bf4497c6",
      "34b5e8e6411c12b80646ffc3a9e3a0ffefc5b21de5834a35168b6cb0ca598550",
      "6351427c1c683764f896111ab0a3ac06971915c663ea373bec093c15bdd75113"
    ]
  ],
  "src/jarvisai/voice/worker.py": [
    "3ab2d7771abed868b60547dda4f97f77a5c725d8574f14ad7202604b45d0d91e",
    [
      "043345de1b02c4eb816868687229d30bead5458e653fe42fd4693ac52848e460",
      "387395635c9f48f17415b3a3cc586b7c52b5591de311d695a2910f133c65a7d7",
      "ce9293b41b41fd86e745b1540ef24aefa967832ee57de670fab0c4b8a2581607"
    ]
  ],
  "tests/test_voice_core.py": [
    "6303ca54245df59c4e9726e9b40ed676e4bf7c37cb8b98cfd149ffdd466b56f5",
    [
      "0c9e61f3126eb9192ce9f70737079c11b1aa87a3e4abfb7aa254e1b4de2e2b2e",
      "b0925a3f890c1e357c5263859f35708d1bae34a318992dbf564254324dd85a63",
      "e26956e3b15ac9fefa2688d94593b0c4fd5df6f8047ea17ecf119c3d0fa619c5",
      "f3b9339a8744c589c12dc28edf1422b766913fed6c143809e2bf6f84dca84257",
      "319ec36d373114c72f7ed5d8196c9ef172c74b402658e5f188649256d946ae9a",
      "ab5ec78ba02ca478e65d84b881f87e6c6858ddc0cd0c06d92bdf01166d1dc043"
    ]
  ],
  "src/jarvisai/ui/voice_bridge.py": [
    "1d4d336321bba8d6cadbac26644ce3ae04cf4a17e1775a4e871ec17a3153fdb8",
    [
      "5e8a8d3a613037cff98163018b0f7ee27d268a9b516a2699cf3d5056ceb1cdb8"
    ]
  ],
  "src/jarvisai/voice/client.py": [
    "8b27f03967e8f7f22a00b981ed69692e474a2a1a888da5ecbaa7727597c9f215",
    [
      "e1d2a8f85335a5da84e6aa58551ab49021bad6677e83135f808d9bf4ecdca037"
    ]
  ],
  "tests/test_voice_integration.py": [
    "c689dea3b533d2c297ca5bd1cd36a1139530f8d03e13a7d564a49ddb805ed05b",
    [
      "e0607f2638638e84ea377365bff4896571a142401203169238e14e358585fcc9"
    ]
  ],
  "tests/test_voice_ipc.py": [
    "f850e8fa20c1259c35dfccf917262e557e6e2bb928e4f1e40369f488c6da25f3",
    [
      "e3108b5526c2f2054b287c547e498fee96db6d5357b15c226396e782fe58beed",
      "75a41cac782f4770747fb9ea0e6e87c72b9ebceec803022b59530db2cd9da7ed"
    ]
  ],
  "src/jarvisai/voice/pipeline.py": [
    "b06bca76f535c99d8bddc2a45ee2323a5ddd30fa1c3559413ba619604852959f",
    [
      "fdf11c50ce14d56c2340f2600e7c5546fe8ef22507f0f2208ea87403a6476897",
      "999a43c70fdb9b5439be91d33da9eeb279ad0078b266b570d4060a1949c5f9f2"
    ]
  ],
  "src/jarvisai/voice/wake_guard.py": [
    "496e62f316ba939603e508fcc2f82f0540adf652121502ec8388031b128c4eb1",
    [
      "9fc2bc4274a1e48c06fbe660c351b8c7063204c179b0d096e4970738e1d8a687"
    ]
  ],
  "tests/test_voice_latency.py": [
    "3c8a6566d8a78369497590b2d01c0713d7e7b16bad9e356d161e13f4e920ed82",
    [
      "5bca8b298ff9d2cbd7789476e1ac7c151958882435994655fb850f193518a8a0"
    ]
  ],
  "src/jarvisai/voice/neural.py": [
    "a4cdcfbe4b73a612466e59aa9f6a474ba6a830ef1fdc6bea52d1db17131bd0eb",
    [
      null,
      "dbd871c9d158cf6de9908aa421bb91a3d71e30eaed80889dae95fad92bf8d51b"
    ]
  ],
  "scripts/setup_neural_voices.py": [
    "3926f0d759d2565f57329e521d64af818ac82bc5a1a6e33d020b6b38a873a581",
    [
      null,
      "04793417708b7221df0b7253b978133b36c6bf3d9e292e6cf12bc67a74e82de8",
      "0edef127a9ad6020450b195a133d80904877cdfdb5013f8c4349959ff7e0023a",
      "28a68fa1598addb67c61b80ae85b593137200e6637d310110ff8283708665fbd"
    ]
  ],
  "src/jarvisai/voice/max_voice.py": [
    "69089f23dfa95ff2d6cc6166cfcd226c216e252f376e63d1f750fadc9e516916",
    [
      null,
      "9eb96c4219d6d4a5cbccf2519f73c1cefeff2724ac29711f8645ba1db6ca7a98",
      "ee87428b8909e18272f5e823eb9b2267ac678ee524be62af5b61de8fb68064ba"
    ]
  ],
  "scripts/qwen_voice_worker.py": [
    "62185b5bae1a2c6da8ff4e7e66cac54dbe8b0a35863bd9c6241346d34fb0a1d9",
    [
      null,
      "c9cac9a89ac74432b0ad8100a2538f799ec5bc01773bba28b8ab722b6800df0d"
    ]
  ],
  "src/jarvisai/agent/responder.py": [
    "1ab67ba0c177865b4989a3d8287d5068516836aec9b97e36f9d290dfaa7f8edc",
    [
      "afc722bb8855b7c29813cf8f6602453bf2dbbf8f9a67538b2a90f03b80e1f408",
      "192f0ed8e543aba301331cd41fc725ec3f70ecee711d898eee57ceb2176f36cc"
    ]
  ],
  "src/jarvisai/voice/audio_in.py": [
    "c6df48b8c3927f06cc713726aebf67f45ba38314678556913cf042ded2f531d0",
    [
      "d943a18bb29cd439c536a79a14a689f631b6c88cda764cdff8872b57e9139be7"
    ]
  ],
  "src/jarvisai/agent/advanced.py": [
    "74f44f3e8677fff374257e8ec5b9f92070f635841704ae82372043de66084cbc",
    [
      "469d5ced8ac01de14c99103f2835abd1bd27f387c0e93e47c7a49dca93b76e38"
    ]
  ],
  "src/jarvisai/agent/core.py": [
    "1ecb384548c982450a97247f0d269da08b1debad838cb78f19b8c61437970337",
    [
      "dde2bb2fa53f3b2b6b49b7008d8d35b1bc7ae08767f97059e44eb2e264387b14"
    ]
  ],
  "src/jarvisai/agent/nlu/__init__.py": [
    "1852707af51f32d1c00f98094299e1d30334f8e870d00cac64bc219de92e6dbc",
    [
      "593b26cb068d97b999a428b9a0a456c67760082d8669415c8bf9bacac225b6a4"
    ]
  ],
  "src/jarvisai/agent/nlu/interaction.py": [
    "beca6a9fd2ced713c7bb400af0f527f81de8d94a97581230d11f486469ab90a1",
    [
      "a385576ff0adae2311e42c7d372242212a6642020ba95e5e27f280f58390fe27"
    ]
  ],
  "src/jarvisai/agent/planner.py": [
    "b1728a432bee3b2a7b74a42fd3b82010e5672ceab3a9a84e766d8c9f92f538d7",
    [
      "4fdbc7e3cde539a923a90d59233be5c9f6ea7cd3853047d525b559fba4b73d01"
    ]
  ],
  "src/jarvisai/i18n/subscription_strings.py": [
    "49a0ae18ebd57832d68bad9bc0b33c85c31ea2a38043ba5a73228be7852b2990",
    [
      "deb24f8fa680a9db32a855626616f9ffd56c993631ca170fc2efcedaf180b7f8",
      "5876ab2ec3ba5e6759905d368842e3f9a28c59042a31e4a3d892392320ebc2b7"
    ]
  ],
  "src/jarvisai/vision/visible_text.py": [
    "126b7728bc91c0a7d260a12dbd4a54776db1322d66a5d072cb8ec32b74570b32",
    [
      "024fc189e97df01d416149fcbe9ce06713579db53a8bcac16d252338d132a93e"
    ]
  ],
  "tests/test_assistant_profiles.py": [
    "34df5e986ea30814ad5f448af5700154a8860c70b557ab621107cd5113dff2cf",
    [
      "63acabe8fdd1e256e281a483e5114950dd23f96b421ccff36682194e041c0bbc"
    ]
  ],
  "tests/test_entitlements_core.py": [
    "c3b184cc4e818459a9f375069020b00be931cab55e9972f7da2adcfdec5ede13",
    [
      "8a6a128c57b721639c111b33fba8847fc32182eb707ca6622e00f1d65d31dfb9"
    ]
  ],
  "tests/test_stage66d_generic_browser_media.py": [
    "3c86024090b91e2ae25aea374926f5cd5cb189a810040010ff979dfee4cfbbb9",
    [
      "9fed7e1df5dd0609e634eb4c350860f862f38e4d055418a37a5a41179926acc8"
    ]
  ],
  "tests/test_tool_catalog.py": [
    "d7b7883ec0b7a8baace3f94e58d9f271c06c564f5308dc2ad86a39236800d45e",
    [
      "ccfcb79a19e678778b5e775d5db0c8af0d62a31b7d06f03f5f8fe393b7a2bb8b"
    ]
  ],
  "src/jarvisai/agent/task_phrases.py": [
    "71e67386a052998e416d03ec7453ced161aee244fa4d98afb427d5fb4d919e68",
    [
      null
    ]
  ],
  "src/jarvisai/tools/web_results.py": [
    "7d4712be4441ec8cec9f7cb46930c491acd84a1283e5155fc3dbfc79a0cca696",
    [
      null
    ]
  ],
  "src/jarvisai/audio/synth.py": [
    "5113827125959116f3cbdb92a9e15409981144f12ad2ca309fd5c679f13191bc",
    [
      "7d01d9d1cb51e10a8230a3d2710d143bbd6bb9bb2c218845b0d71c499c366cb4",
      "879b9eb5a952b410b64b69fd7fdcff36f40eba32059875004ddab2b28688efe2"
    ]
  ],
  "src/jarvisai/system/monitor.py": [
    "7a5dc0081ec2dbad11746360af3e4e373724e84522d1de71fd97c44d3f6e1556",
    [
      "02891d042bcf4f1f563f3fe69ef80838c405de0936334051e65020de110aa34a"
    ]
  ],
  "tests/test_monitor_i18n.py": [
    "27b567b0354054a54ae1205d77f5cf57bfa1adfc75f667b0add7d20e5c7d970d",
    [
      "522651aff9750eddf37ef039861986b75c54ce9ca28b1a2ac9957965a6c01203"
    ]
  ],
  "tests/test_stage1_runtime_install.py": [
    "bc1e4afb1701c8c645708a65ad4340dbaa06640de0c2fce0179e0c52bd40b603",
    [
      "8bf66bf0bc564bee89aa4d43491754a97d4ff562418f58f7eda66633c39d9c7c",
      "916b1c38c24d203b70cfa2aec6e88cf56e2871433b156aed261b1764bfb64a8c",
      "e977b1d078a5311d8cc201621770ec81a03d381e4bb2a084c023f30b77a61b6d"
    ]
  ],
  "src/jarvisai/chat/startup_failure.py": [
    "7770a28ea5296f5b769bf019cf6f914dea694c6aa0c9bd4ee3666e2e9de82126",
    [
      "24f0c2f9f5e1d28be6cb6873a775141a6d55a40088e4063adf3ea7dc4b751b5e"
    ]
  ],
  "tests/data/stage64e_nlu_baseline.json": [
    "1161649014acb2a49f7fc50c0cb5518845f068fb9529f55143e414f86c7fee08",
    [
      "1eea63a7774e30b216188ec755f67d0af86273428a371a67ec103a3c42cb4873"
    ]
  ],
  "src/jarvisai/audio/manager.py": [
    "05ad5255a4f5b77cc4831d792630bdb32e2ef8d8381d3350343e1d38a68bd92e",
    [
      "c1f8bc9b6e958cab1c86da2b6e8b17f3f2bc478a9f425e7ef9129595a8602ee7"
    ]
  ],
  "tests/test_stage66a_collapsible_chat.py": [
    "ede3341d130688b1a68cf70254f2bb08aa2a62652694814f1f53c8c97ecba644",
    [
      "2a4b38856e75ab71c037ddd3f3a43d49afee17e7dc6e92c3c1731a5beb918acb"
    ]
  ]
}''')


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replace_file(source: Path, target: Path) -> None:
    fd, name = tempfile.mkstemp(prefix=".rc51-", dir=target.parent)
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

    backup = project / "backups" / f"rc51-{uuid4().hex[:8]}"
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
    print(f"RC51 установлен: {project}")
    if backup:
        print(f"Резервная копия: {backup}")
    print(f"Запуск: {project / 'scripts' / 'run.ps1'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
