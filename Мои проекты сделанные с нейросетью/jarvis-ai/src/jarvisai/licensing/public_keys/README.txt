Публичные ключи издателя лицензий (только ПУБЛИЧНЫЕ; приватный ключ никогда не хранится здесь).

Формат файла `<kid>.pub.json`:
  {"kid": "...", "alg": "Ed25519", "public_key": "<base64url, 32 байта>", "purpose": "production"}

purpose = "production"  — боевой ключ, лицензии считаются настоящими;
purpose = "development" — тестовый ключ: статус лицензии помечается is_test (НЕ реальная покупка).
                          Такие ключи доверяются ТОЛЬКО в development-сборке
                          (src/jarvisai/build_flags.py: BUILD_CHANNEL = "development"). В production-сборке
                          `default_keyring()` их отбрасывает, а `scripts/build_channel.py check-release`
                          требует убрать их из дерева релиза.

СЕЙЧАС: здесь лежит `dev-local-2026.pub.json` (development) — для локальной активации PRO/MAX при
разработке. Боевого ключа издателя ещё нет.
Приватный ключ `dev-local-2026.private.pem` хранится ВНЕ проекта и в архивы не попадает.
Новая пара: scripts/license_tool.py keygen --kid <kid> --purpose development --out <каталог_вне_проекта>
Выпуск лицензии: scripts/license_tool.py issue-dev --key <private.pem> --plan pro|max
