"""Оценка NLU на РУЧНОМ проверочном наборе data/nlu/eval.jsonl (в обучении не участвует).

    python scripts/nlu_eval.py [--verbose]
Печатает точность намерений, точность слотов (проверяются только указанные в наборе), ошибки и
распределение уверенности — по нему подбирается порог MIN_CONF.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from jarvisai.agent.nlu import MIN_CONF, NLU  # noqa: E402
from jarvisai.agent.nlu.normalize import light  # noqa: E402
from jarvisai.agent.nlu.slots import extract  # noqa: E402


def slot_match(want: dict, got: dict) -> bool:
    for k, v in want.items():
        g = got.get(k)
        if isinstance(v, str) and isinstance(g, str):
            if v.lower() not in g.lower() and g.lower() not in v.lower():
                return False
        elif g != v:
            return False
    return True


def evaluate(path: Path = ROOT / "data" / "nlu" / "eval.jsonl", nlu: NLU | None = None) -> dict:
    nlu = nlu or NLU()
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    ok = slot_ok = slot_total = 0
    errors, slot_errors, confs = [], [], []
    per = Counter(), Counter()
    for r in rows:
        if r.get("route") == "local":
            intents = nlu.parse(r["text"])
            label, confidence, local_slots = (
                (intents[0].name, intents[0].confidence, intents[0].slots) if len(intents) == 1
                else ("unknown", 0.0, {})
            )
        else:
            pred = nlu.predict(r["text"])
            label, confidence, local_slots = pred.label, pred.confidence, None
        good = label == r["intent"] and confidence >= MIN_CONF
        ok += good
        per[0][r["intent"]] += 1
        per[1][r["intent"]] += good
        confs.append((confidence, good))
        if not good:
            errors.append((r["text"], r["intent"], label, round(confidence, 2)))
        if r["slots"] and label == r["intent"]:
            slot_total += 1
            got = local_slots if local_slots is not None else extract(r["intent"], light(r["text"]))
            if slot_match(r["slots"], got):
                slot_ok += 1
            else:
                slot_errors.append((r["text"], r["slots"], got))
    return {"n": len(rows), "intent_acc": ok / len(rows), "slot_acc": slot_ok / max(1, slot_total),
            "slot_total": slot_total, "errors": errors, "slot_errors": slot_errors, "confs": confs, "per": per}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--verbose", action="store_true")
    ap.parse_args()
    res = evaluate()
    print(f"намерения: {res['intent_acc']:.1%} ({res['n']} фраз, порог {MIN_CONF})")
    print(f"слоты:     {res['slot_acc']:.1%} ({res['slot_total']} фраз со слотами)")
    for e in res["errors"]:
        print("  ОШИБКА намерения:", e)
    for e in res["slot_errors"]:
        print("  ОШИБКА слота:    ", e)
    good = sorted(c for c, g in res["confs"] if g)
    bad = sorted(c for c, g in res["confs"] if not g)
    if good:
        print(f"уверенность верных: мин {good[0]:.2f}, 10-й перцентиль {good[len(good) // 10]:.2f}")
    if bad:
        print(f"уверенность ошибок: макс {bad[-1]:.2f}")


if __name__ == "__main__":
    main()
