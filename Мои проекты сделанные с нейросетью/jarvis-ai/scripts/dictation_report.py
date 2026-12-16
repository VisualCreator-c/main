"""Print recent text-free dictation diagnostics; does not record audio or run commands."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from jarvisai.settings.paths import app_data_dir
from jarvisai.chat.dictation_diagnostics import DictationDiagnostics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', type=Path, help='Optional diagnostics.json path')
    args = parser.parse_args()
    path = args.file or app_data_dir() / 'dictation_diagnostics.json'
    if not path.exists():
        print('Отчёта пока нет. Используйте микрофон в ИИ-чате и повторите команду.')
        return 1
    report = DictationDiagnostics(path)
    print(json.dumps({'schema': 1, 'sessions': report.records}, ensure_ascii=False, indent=2))
    print('\nТекст речи и ответов в этом отчёте не сохраняется.')
    print('capture_failed: захват/распознавание; not_installed: модель не установлена;')
    print('generation_failed: распознавание прошло, ошибка при генерации ответа;')
    print('recognized: текст получен, отправка ещё не зафиксирована; completed: ответ получен.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
