"""Проверка списка модулей PyInstaller и готового каталога перед запуском Inno Setup."""
from pathlib import Path
import sys

EXCLUDES = ("jarvisai.licensing.issuer", "jarvisai.licensing.dev_issuer", "jarvisai.billing.mock")
DENIED = {"ui_preview_keys.json", "dev-ui-preview-2026.pub.json", "license_tool", "dev_issuer", "issuer", "license.token"}


def check_names(names):
    for entry in names:
        name = str(entry).replace("\\", "/").lower()
        part = name.rsplit("/", 1)[-1]
        stem = part.split(".", 1)[0]
        if (name in EXCLUDES or part in DENIED or stem in DENIED or part.endswith(".private.pem")
                or part.endswith((".pfx", ".p12", ".key"))):
            raise ValueError(f"Запрещённый файл в пакете тестера: {entry}")


if __name__ == "__main__":
    root = Path(sys.argv[1])
    if not (root / "JarvisAI.exe").is_file():
        raise SystemExit("Не найден JarvisAI.exe")
    check_names(p.relative_to(root) for p in root.rglob("*") if p.is_file())
