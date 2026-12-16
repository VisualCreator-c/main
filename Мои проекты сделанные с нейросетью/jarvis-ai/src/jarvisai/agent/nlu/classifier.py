"""Классификатор намерений: хэшированные признаки (слова, биграммы, символьные n-граммы) → линейная модель.

В рантайме нужен только numpy; обучается скриптом scripts/nlu_train.py (scikit-learn, на машине
разработчика). Это не LLM: ~40 классов, веса порядка 1 МБ, ответ за доли миллисекунды.
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass
from pathlib import Path

from jarvisai.settings.paths import resource_path

import numpy as np

DIM = 1 << 13
MODEL_PATH = resource_path("jarvisai/agent/nlu/model/intent_v1.npz")


def features(text: str) -> np.ndarray:
    """Индексы признаков (без повторов). Одна и та же функция — в обучении и в рантайме."""
    words = text.split()
    feats: set[str] = {f"w:{w}" for w in words}
    feats.update(f"b:{a}_{b}" for a, b in zip(words, words[1:]))
    if words:
        feats.add(f"f:{words[0]}")                      # первое слово — глагол: сильный сигнал
    for w in words:
        pad = f"^{w}$"
        for n in (3, 4, 5):
            feats.update(f"c:{pad[i:i + n]}" for i in range(len(pad) - n + 1))
    return np.fromiter((zlib.crc32(f.encode()) % DIM for f in feats), dtype=np.int64, count=len(feats))


@dataclass(frozen=True)
class Prediction:
    label: str
    confidence: float
    runner_up: tuple[str, float]


class IntentClassifier:
    def __init__(self, weights: np.ndarray, bias: np.ndarray, labels: list[str]) -> None:
        self._w, self._b, self.labels = weights.astype(np.float32), bias.astype(np.float32), labels

    @staticmethod
    def load(path: Path = MODEL_PATH) -> "IntentClassifier":
        with np.load(path, allow_pickle=False) as z:
            return IntentClassifier(z["w"], z["b"], [str(x) for x in z["labels"]])

    def scores(self, text: str) -> np.ndarray:
        idx = features(text)
        if idx.size == 0:
            return np.full(len(self.labels), 1.0 / len(self.labels), dtype=np.float32)
        logits = self._w[idx].sum(axis=0) / np.sqrt(idx.size) + self._b
        e = np.exp(logits - logits.max())
        return e / e.sum()

    def predict(self, text: str) -> Prediction:
        p = self.scores(text)
        order = np.argsort(p)[::-1]
        return Prediction(self.labels[order[0]], float(p[order[0]]),
                          (self.labels[order[1]], float(p[order[1]])))
