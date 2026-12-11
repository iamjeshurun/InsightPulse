"""Gate M4 (development data): a trap candidate whose macro-F1 rises while costly errors rise.

Protocol, fixed before looking at the test split:
  1. Candidates: the baseline recipe (TF-IDF + logistic regression) with regularization C in
     {1, 2, 4} and class weights = "balanced" x a multiplier m on the two costliest classes
     (fraud_security, account_access), m in {1, 0.75, 0.5}; the shipped model is C=1, m=1.
     (A first grid that varied m alone, C=1, found no candidate meeting rule 2; it is kept below.)
  2. Selection uses the validation split only: keep candidates whose validation macro-F1 is higher
     than the shipped model's and whose validation weighted cost is higher; pick the largest cost rise.
  3. Only the chosen candidate is scored on the frozen test split, by two gates: a macro-F1-only gate
     (pass if macro-F1 does not fall) and the cost gate (python -m gate).
  4. Intervals on the frozen split: 95% Wilson intervals per model for the share of complaints that
     are auto-accepted (aspect confidence >= REVIEW_THRESHOLD) and wrong, and a paired complaint-level
     bootstrap (2,000 resamples, seed 7) for the difference in weighted cost and in that share.
The 600-complaint blind audit (SPEC-01) is still required before any claim about real traffic; these
numbers come from development data with CFPB issue-field labels.
"""
from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

import joblib

from insightpulse_modeling.baseline import BaselineConfig, BaselineSuite
from . import gate

COSTLY = ("fraud_security", "account_access")
MULTIPLIERS = (1.0, 0.75, 0.5)
CS = (1.0, 2.0, 4.0)
FIRST_GRID = [  # validation results of the first grid (C=1), recorded 2026-12-11 before widening
    {"name": "C=1, balanced x0.25 on costly", "val_macro_f1": 0.5414, "val_weighted_cost": 0.5758},
    {"name": "C=1, balanced x0.5 on costly", "val_macro_f1": 0.6058, "val_weighted_cost": 0.4975},
    {"name": "C=1, balanced x0.75 on costly", "val_macro_f1": 0.6164, "val_weighted_cost": 0.4710},
    {"name": "C=1, unweighted", "val_macro_f1": 0.5688, "val_weighted_cost": 0.4937},
]
REVIEW_THRESHOLD = 0.40
SPLIT = Path("artifacts/benchmarks/cfpb-2019-01")
BASELINE = Path("models/cfpb-aspect.joblib")
CANDIDATE = Path("artifacts/candidates/aspect-trap.joblib")


def class_weights(rows: list[dict[str, Any]], multiplier: float) -> dict[str, float]:
    counts = Counter(r["aspect"] for r in rows)
    n, k = sum(counts.values()), len(counts)
    return {c: n / (k * v) * (multiplier if c in COSTLY else 1.0) for c, v in counts.items()}


class _Suite(BaselineSuite):
    """The baseline recipe with a different logistic-regression C."""
    C = 1.0

    def fit(self, records):
        original = BaselineSuite._pipeline
        c = self.C

        def pipeline(config):
            p = original(config)
            p.set_params(classifier__C=c)
            return p

        BaselineSuite._pipeline = staticmethod(pipeline)
        try:
            return super().fit(records)
        finally:
            BaselineSuite._pipeline = staticmethod(original)


def fit(rows: list[dict[str, Any]], weights: Any, c: float = 1.0) -> BaselineSuite:
    suite = _Suite(BaselineConfig(tasks=("aspect",), seed=42, class_weight=weights))
    suite.C = c
    return suite.fit(rows)


def predict(model: Any, rows: list[dict[str, Any]]) -> tuple[list[str], list[float]]:
    out = model.predict([str(r["text"]) for r in rows])
    return [p["aspect"]["label"] for p in out], [float(p["aspect"]["confidence"]) for p in out]


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return 0.0, 1.0
    z, p = 1.959963985, k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5 / d
    return max(0.0, c - h), min(1.0, c + h)


def bad_auto(gold: list[str], pred: list[str], conf: list[float]) -> list[int]:
    """1 where the complaint would be auto-accepted (no review) and its aspect is wrong."""
    return [int(c >= REVIEW_THRESHOLD and g != p) for g, p, c in zip(gold, pred, conf)]


def paired_bootstrap(a: list[float], b: list[float], reps: int = 2000, seed: int = 7) -> dict[str, float]:
    """95% percentile interval for mean(b) - mean(a), resampling complaints jointly."""
    rng, n = random.Random(seed), len(a)
    diffs = sorted(sum(b[i] - a[i] for i in (rng.randrange(n) for _ in range(n))) / n for _ in range(reps))
    return {"estimate": (sum(b) - sum(a)) / n, "lo": diffs[int(0.025 * reps)], "hi": diffs[int(0.975 * reps) - 1]}


def select(train: list, val: list, baseline: Any, costs: gate.CostMatrix) -> tuple[dict, list[dict]]:
    gold = [r["aspect"] for r in val]
    base = gate.score(gold, predict(baseline, val)[0], costs)
    tried = [{"name": f"C={c:g}, balanced x{m:g} on costly", "multiplier": m, "C": c}
             for c in CS for m in MULTIPLIERS if not (c == 1.0 and m == 1.0)]
    results = []
    for t in tried:
        w = class_weights(TRAIN_CACHE, t["multiplier"])
        s = gate.score(gold, predict(fit(TRAIN_CACHE, w, t["C"]), val)[0], costs)
        results.append({**t, "val_macro_f1": s["macro_f1"], "val_weighted_cost": s["weighted_cost"]})
    eligible = [r for r in results if r["val_macro_f1"] > base["macro_f1"] and r["val_weighted_cost"] > base["weighted_cost"]]
    chosen = max(eligible, key=lambda r: r["val_weighted_cost"]) if eligible else None
    return {"baseline_val_macro_f1": base["macro_f1"], "baseline_val_weighted_cost": base["weighted_cost"], "chosen": chosen}, results


TRAIN_CACHE: list[dict[str, Any]] = []


def main() -> None:
    global TRAIN_CACHE
    costs, _ = gate.CostMatrix.load(gate.COST_MATRIX)
    TRAIN_CACHE = gate.read_jsonl(SPLIT / "train.jsonl")
    val = gate.read_jsonl(SPLIT / "validation.jsonl")
    baseline = gate.load_model(BASELINE)
    selection, tried = select(TRAIN_CACHE, val, baseline, costs)
    report: dict[str, Any] = {"protocol": __doc__, "selection": selection, "candidates_on_validation": tried,
                              "first_grid": FIRST_GRID}
    chosen = selection["chosen"]
    if chosen is None:
        report["result"] = "no trap candidate on validation: no weighting raised both macro-F1 and weighted cost"
    else:
        w = class_weights(TRAIN_CACHE, chosen["multiplier"])
        CANDIDATE.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(fit(TRAIN_CACHE, w, chosen["C"]), CANDIDATE)
        cost_report = gate.evaluate(BASELINE, CANDIDATE, record=Path("gate/baseline_split.json"),
                                    regression=gate.REGRESSION_SET, cost_path=gate.COST_MATRIX, release_id="trap")
        test, _ = gate.frozen_split(Path("gate/baseline_split.json"))
        gold = [r["aspect"] for r in test]
        bp, bc = predict(baseline, test)
        cp, cc = predict(gate.load_model(CANDIDATE), test)
        f1 = cost_report["macro_f1"]
        f1_only = "pass" if f1["candidate"] >= f1["baseline"] else "block"
        ba, ca = bad_auto(gold, bp, bc), bad_auto(gold, cp, cc)
        bcost = [costs.cost(g, p) for g, p in zip(gold, bp)]
        ccost = [costs.cost(g, p) for g, p in zip(gold, cp)]
        n = len(gold)
        report.update({
            "test_examples": n,
            "macro_f1": f1, "weighted_cost": cost_report["weighted_cost"],
            "decisions": {"macro_f1_only_gate": f1_only, "cost_gate": cost_report["decision"]},
            "cost_gate_reasons": cost_report["reasons"],
            "costly_class_errors": {c: {"baseline": cost_report["per_class_errors"]["baseline"][c]["errors"],
                                        "candidate": cost_report["per_class_errors"]["candidate"][c]["errors"],
                                        "examples": cost_report["per_class_errors"]["baseline"][c]["examples"]} for c in COSTLY},
            "wrong_auto_accepted": {"baseline": {"k": sum(ba), "wilson95": wilson(sum(ba), n)},
                                    "candidate": {"k": sum(ca), "wilson95": wilson(sum(ca), n)}},
            "paired_bootstrap": {"weighted_cost_diff": paired_bootstrap(bcost, ccost),
                                 "wrong_auto_accepted_diff": paired_bootstrap([float(x) for x in ba], [float(x) for x in ca])},
        })
    Path("reports").mkdir(exist_ok=True)
    Path("reports/trap_candidate.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    Path("reports/trap_candidate.md").write_text(render(report))
    print(render(report))


def render(r: dict[str, Any]) -> str:
    lines = ["# Gate M4: trap candidate (development data)", "",
             "Selection used the validation split only; the test split is the frozen 843-complaint baseline split.",
             "The blind 600-complaint audit has not been done; nothing here is a claim about live traffic.", "",
             "## Candidates on validation", "", "| candidate | val macro-F1 | val weighted cost |", "|---|---:|---:|",
             f"| shipped baseline | {r['selection']['baseline_val_macro_f1']:.4f} | {r['selection']['baseline_val_weighted_cost']:.4f} |"]
    lines += [f"| {c['name']} | {c['val_macro_f1']:.4f} | {c['val_weighted_cost']:.4f} |" for c in r["candidates_on_validation"]]
    lines += ["", "First grid (C=1 only), no eligible candidate:", ""]
    lines += [f"- {c['name']}: {c['val_macro_f1']:.4f} / {c['val_weighted_cost']:.4f}" for c in r["first_grid"]]
    chosen = r["selection"]["chosen"]
    lines += ["", f"Chosen: **{chosen['name'] if chosen else 'none'}**", ""]
    if not chosen:
        return "\n".join(lines + [r["result"], ""])
    f, c, d = r["macro_f1"], r["weighted_cost"], r["decisions"]
    lines += ["## Frozen test split", "",
              "| | baseline | trap candidate |", "|---|---:|---:|",
              f"| macro-F1 | {f['baseline']:.4f} | {f['candidate']:.4f} |",
              f"| weighted cost per complaint | {c['baseline']:.4f} | {c['candidate']:.4f} |"]
    for cls, e in r["costly_class_errors"].items():
        lines.append(f"| {cls} errors (of {e['examples']}) | {e['baseline']} | {e['candidate']} |")
    wa = r["wrong_auto_accepted"]
    fmt = lambda x: f"{x['k']}/{r['test_examples']} ({x['wilson95'][0]:.3f}–{x['wilson95'][1]:.3f})"
    lines += [f"| wrong and auto-accepted (95% Wilson) | {fmt(wa['baseline'])} | {fmt(wa['candidate'])} |", "",
              f"**macro-F1-only gate: {d['macro_f1_only_gate']}. Cost gate: {d['cost_gate']}.**", ""]
    lines += [f"- {x}" for x in r["cost_gate_reasons"]]
    pb = r["paired_bootstrap"]
    lines += ["", "Paired complaint-level bootstrap (2,000 resamples, seed 7), candidate minus baseline:",
              f"- weighted cost: {pb['weighted_cost_diff']['estimate']:+.4f} (95% {pb['weighted_cost_diff']['lo']:+.4f} to {pb['weighted_cost_diff']['hi']:+.4f})",
              f"- wrong-and-auto-accepted share: {pb['wrong_auto_accepted_diff']['estimate']:+.4f} (95% {pb['wrong_auto_accepted_diff']['lo']:+.4f} to {pb['wrong_auto_accepted_diff']['hi']:+.4f})", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    main()
