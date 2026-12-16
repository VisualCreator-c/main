"""Скачивание компактных моделей Vosk (ru, en-us) в %APPDATA%\\JarvisAI\\models\\vosk (или в --dest).

Запускается ВРУЧНУЮ и только по вашему согласию: приложение само ничего не скачивает.
Контрольные суммы не зашиты в код (их нельзя вписывать по памяти): скрипт вычисляет sha256 скачанного
архива и печатает его; если задан --sha256-file (строки «sha256  имя.zip»), сверяет и отказывается
распаковывать при несовпадении. Лицензии моделей — Apache-2.0 (см. THIRD_PARTY_LICENSES.md).

    python scripts/fetch_vosk_models.py                 # обе модели
    python scripts/fetch_vosk_models.py --only ru
    python scripts/fetch_vosk_models.py --dest D:\\models\\vosk
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

BASE = "https://alphacephei.com/vosk/models/"
MODELS = {"ru": "vosk-model-small-ru-0.22", "en": "vosk-model-small-en-us-0.15"}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_expected(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            out[parts[-1].strip("*")] = parts[0].lower()
    return out


def safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    root = dest.resolve()
    for m in zf.namelist():
        target = (dest / m).resolve()
        if root not in target.parents and target != root:
            raise RuntimeError(f"небезопасный путь в архиве: {m}")
    zf.extractall(dest)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dest", type=Path)
    ap.add_argument("--only", choices=sorted(MODELS))
    ap.add_argument("--sha256-file", type=Path)
    args = ap.parse_args()
    if args.dest is None:
        from jarvisai.settings.paths import app_data_dir
        args.dest = app_data_dir() / "models" / "vosk"
    args.dest.mkdir(parents=True, exist_ok=True)
    expected = load_expected(args.sha256_file)
    for lang, name in MODELS.items():
        if args.only and args.only != lang:
            continue
        if (args.dest / name / "am").exists():
            print(f"[{lang}] {name}: уже установлена")
            continue
        zip_path = args.dest / f"{name}.zip"
        print(f"[{lang}] скачиваю {BASE}{name}.zip …")
        try:
            with urllib.request.urlopen(BASE + name + ".zip", timeout=60) as r, open(zip_path, "wb") as out:
                shutil.copyfileobj(r, out)
        except OSError as exc:
            print(f"[{lang}] не удалось скачать: {exc}")
            return 1
        digest = sha256_of(zip_path)
        print(f"[{lang}] sha256 = {digest}")
        want = expected.get(f"{name}.zip")
        if want and want != digest:
            print(f"[{lang}] КОНТРОЛЬНАЯ СУММА НЕ СОВПАЛА (ожидалась {want}) — архив не распакован")
            return 2
        if not want:
            print(f"[{lang}] ожидаемой суммы нет — сверьте sha256 вручную с первоисточником")
        with zipfile.ZipFile(zip_path) as zf:
            safe_extract(zf, args.dest)
        zip_path.unlink()
        print(f"[{lang}] установлена: {args.dest / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
