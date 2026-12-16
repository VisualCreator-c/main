# Лицензия для закрытого теста

Программа запускается на FREE без регистрации. Для частной раздачи используется канал development. Владельцу нужен собственный закрытый ключ Ed25519 вне дерева проекта. Если соответствующей пары ещё нет, один раз создайте её в новой пустой папке. Не повторяйте keygen поверх действующего ключа.

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py scripts/license_tool.py keygen --kid closed-test --purpose development --out "$env:USERPROFILE\JarvisSigning"
Copy-Item "$env:USERPROFILE\JarvisSigning\closed-test.pub.json" src/jarvisai/licensing/public_keys/
```

Соберите установщик после копирования открытого ключа. Выдайте тестеру только напечатанный токен.

```powershell
& $py scripts/license_tool.py issue-dev --key "$env:USERPROFILE\JarvisSigning\closed-test.private.pem" --plan pro --id TEST-01 --days 7
```

В разделе «Подписка» вставьте токен и нажмите «Активировать». Должны появиться PRO и тестовый статус. Чтобы проверить FREE на следующий день, нажмите «Удалить лицензию и вернуться на FREE» и подтвердите. Локальный сброс применяется в открытом окне. Параметр days определяет срок до expires_at, политика льготного периода учитывается отдельно.

Команда `python scripts/build_channel.py check-release` проверяет канал и файлы в каталоге доверенных ключей. Для RC52 она указывает development и два открытых development-ключа dev-local-2026 и dev-ui-preview-2026. Для production нужно переключить канал, убрать development-ключи и установить открытый ключ издателя.

## Будущий новогодний ключ

Владелец создаёт отдельную боевую пару. Для сборки production нужен токен PRO со сроком до 2027-02-01, без привязки к устройству, с status=trial либо grace_days=0 и подписью боевого ключа. Стандартные семь дней льготы иначе продлевают доступ.
