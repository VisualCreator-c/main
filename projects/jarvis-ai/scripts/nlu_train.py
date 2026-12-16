"""Обучение классификатора намерений Jarvis Core (нужен scikit-learn: только на машине разработчика).

    python scripts/nlu_train.py            # данные → model/intent_v1.npz + метрики на ручном наборе
Веса сохраняются в float16 (≈ 0,5 МБ): в рантайме достаточно numpy.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402
from scipy.sparse import csr_matrix  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402

from jarvisai.agent.nlu import data as nlu_data  # noqa: E402
from jarvisai.agent.nlu.classifier import DIM, MODEL_PATH, features  # noqa: E402
from jarvisai.agent.nlu.normalize import normalize  # noqa: E402


def matrix(texts: list[str]) -> csr_matrix:
    rows, cols, vals = [], [], []
    for r, t in enumerate(texts):
        idx = features(normalize(t))
        rows += [r] * len(idx)
        cols += idx.tolist()
        vals += [1.0 / np.sqrt(max(1, len(idx)))] * len(idx)
    return csr_matrix((vals, (rows, cols)), shape=(len(texts), DIM), dtype=np.float32)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-template", type=int, default=14)
    ap.add_argument("--C", type=float, default=30.0)
    ap.add_argument("--out", type=Path, default=MODEL_PATH)
    args = ap.parse_args()
    data = nlu_data.generate(args.per_template)
    texts, labels = [t for t, _ in data], [l for _, l in data]
    names = sorted(set(labels))
    y = np.array([names.index(l) for l in labels])
    clf = LogisticRegression(C=args.C, max_iter=400)
    clf.fit(matrix(texts), y)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(args.out, w=clf.coef_.T.astype(np.float16), b=clf.intercept_.astype(np.float16),
                        labels=np.array(names))
    print(f"обучено на {len(texts)} примерах, {len(names)} намерений → {args.out} ({args.out.stat().st_size // 1024} КБ)")


if __name__ == "__main__":
    main()
