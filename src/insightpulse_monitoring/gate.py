"""Release gate (SPEC-01 M2): block a candidate classifier when costly errors rise.

Commands (run from the repository root):
  python -m gate evaluate --baseline M --candidate M --out reports/<release_id>.json [--expect pass|block]
  python -m gate damage --flip fraud_security --to other --out artifacts/candidates/x.joblib
  python -m gate build-regression --database insightpulse.db --out gate/regression_set.jsonl
  python -m gate release --id r001 --baseline M --candidate M      (writes releases/r001.json + reports/r001.json)
  python -m gate rerun --release releases/r001.json                (re-derives the report; must match)

Evaluation data: the frozen held-out split recorded in gate/baseline_split.json (only if the local
files match the record) plus gate/regression_set.jsonl (adjudicated review-queue corrections).
Decision: "block" if any threshold in gate/cost_matrix.yaml is exceeded, "inconclusive" if there is
no usable evaluation data, else "pass". Macro-F1 is reported but never decides on its own.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import warnings
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterable

import yaml

from . import baseline_check
from .continuous_eval import load_feedback

TASK = "aspect"
COST_MATRIX = Path("gate/cost_matrix.yaml")
REGRESSION_SET = Path("gate/regression_set.jsonl")
EXIT = {"pass": 0, "block": 1, "inconclusive": 2}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- cost matrix

class CostMatrix:
    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.default = float(spec.get("default", 1))
        self.labels = list(spec.get("labels", []))
        self.rules = [(r["gold"], r["predicted"], float(r["cost"])) for r in spec.get("costs", [])]
        self.thresholds = dict(spec.get("thresholds", {}))

    @classmethod
    def load(cls, path: Path) -> tuple["CostMatrix", str]:
        raw = path.read_bytes()
        return cls(yaml.safe_load(raw)), sha256_bytes(raw)

    def cost(self, gold: str, predicted: str) -> float:
        """0 when correct; otherwise the highest matching rule, else the default."""
        if gold == predicted:
            return 0.0
        matching = [c for g, p, c in self.rules if g in (gold, "*") and p in (predicted, "*")]
        return max(matching) if matching else self.default

    def miss_cost(self, gold: str) -> float:
        others = [label for label in self.labels if label != gold] or ["__other__"]
        return max(self.cost(gold, p) for p in others)


# ---------------------------------------------------------------- metrics

def score(gold: list[str], predicted: list[str], costs: CostMatrix) -> dict[str, Any]:
    from sklearn.metrics import f1_score

    labels = sorted(set(gold) | set(predicted))
    per_class: dict[str, dict[str, Any]] = {}
    for label in sorted(set(gold)):
        rows = [(g, p) for g, p in zip(gold, predicted) if g == label]
        errors = [p for g, p in rows if p != g]
        per_class[label] = {
            "examples": len(rows),
            "errors": len(errors),
            "cost": sum(costs.cost(label, p) for p in errors),
            "confused_with": dict(sorted(Counter(errors).items())),
        }
    total_cost = sum(costs.cost(g, p) for g, p in zip(gold, predicted))
    return {
        "examples": len(gold),
        "macro_f1": float(f1_score(gold, predicted, labels=labels, average="macro", zero_division=0)) if gold else None,
        "weighted_cost": total_cost / len(gold) if gold else None,
        "per_class_errors": per_class,
    }


def predict_labels(model: Any, texts: list[str]) -> list[str]:
    return [str(p[TASK]["label"]) for p in model.predict(texts)] if texts else []


def decide(base: dict[str, Any], cand: dict[str, Any], reg: dict[str, Any] | None, costs: CostMatrix) -> tuple[str, list[str]]:
    t = costs.thresholds
    if base["examples"] == 0 and not (reg and reg["items"]):
        return "inconclusive", ["no usable evaluation data (frozen split missing or mismatched, regression set empty)"]
    reasons: list[str] = []
    if base["examples"]:
        rise = cand["weighted_cost"] - base["weighted_cost"]
        if rise > t["max_weighted_cost_increase"]:
            reasons.append(f"weighted cost rose {base['weighted_cost']:.4f} -> {cand['weighted_cost']:.4f} "
                           f"(+{rise:.4f} > {t['max_weighted_cost_increase']})")
        for label, b in base["per_class_errors"].items():
            if costs.miss_cost(label) < t["costly_class_min_cost"]:
                continue
            c = cand["per_class_errors"].get(label, {"errors": 0})
            if c["errors"] - b["errors"] > t["max_costly_class_error_increase"]:
                reasons.append(f"{label} errors rose {b['errors']} -> {c['errors']} "
                               f"(+{c['errors'] - b['errors']} > {t['max_costly_class_error_increase']})")
    if reg and len(reg["losses"]) > t["allow_regression_set_losses"]:
        reasons.append(f"{len(reg['losses'])} regression item(s) newly wrong: {', '.join(reg['losses'][:5])}")
    return ("block" if reasons else "pass"), reasons


# ---------------------------------------------------------------- data

def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def frozen_split(record_path: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The recorded held-out test split, or nothing if no copy matches the record.

    Prefers the committed copy of the test file (same path on every machine, so release reports
    rerun identically anywhere); falls back to the full local split. Either must match the record.
    """
    record = baseline_check.load_record(record_path)
    status: dict[str, Any] = {"record": str(record_path), "name": record["name"], "test_ids_sha256": record["test_ids_sha256"]}
    why: list[str] = []
    committed = record.get("committed_test_path")
    if committed:
        path = Path(committed) if Path(committed).is_absolute() else record_path.parent.parent / committed
        if path.exists():
            rows = read_jsonl(path)
            ids = baseline_check.ids_digest([str(r["id"]) for r in rows])
            if baseline_check.sha256(path) == record["file_sha256"]["test"] and ids == record["test_ids_sha256"]:
                return rows, {**status, "used": True, "source": committed}
            why.append("committed test copy differs from the record")
        else:
            why.append(f"{committed} missing")
    data_dir = Path(record["data_dir"])
    if all((data_dir / f"{n}.jsonl").exists() for n in baseline_check.SPLITS):
        identity = baseline_check.split_identity(data_dir)
        if identity["file_sha256"] == record["file_sha256"] and identity["test_ids_sha256"] == record["test_ids_sha256"]:
            return read_jsonl(data_dir / "test.jsonl"), {**status, "used": True, "source": str(data_dir / "test.jsonl")}
        why.append("local split differs from the recorded baseline")
    else:
        why.append(f"{data_dir} not present (Git-ignored)")
    return [], {**status, "used": False, "why": "; ".join(why)}


def regression_items(path: Path) -> list[dict[str, Any]]:
    items = read_jsonl(path)
    for item in items:
        missing = {"id", "text", "gold_label", "source", "adjudicated_at"} - set(item)
        if missing or item["source"] != "review_queue":
            raise ValueError(f"bad regression item {item.get('id')}: missing {sorted(missing)} or wrong source")
    return items


def load_model(path: Path) -> Any:
    import joblib

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # version drift is recorded in M1's report
        return joblib.load(path)


# ---------------------------------------------------------------- commands

def evaluate(baseline_path: Path, candidate_path: Path, *, record: Path, regression: Path, cost_path: Path,
             release_id: str) -> dict[str, Any]:
    costs, cost_sha = CostMatrix.load(cost_path)
    baseline, candidate = load_model(baseline_path), load_model(candidate_path)
    test, split_status = frozen_split(record)
    texts, gold = [str(r["text"]) for r in test], [str(r[TASK]) for r in test]
    base = score(gold, predict_labels(baseline, texts), costs)
    cand = score(gold, predict_labels(candidate, texts), costs)

    items = regression_items(regression)
    reg = None
    if items:
        rt, rg = [i["text"] for i in items], [i["gold_label"] for i in items]
        bp, cp = predict_labels(baseline, rt), predict_labels(candidate, rt)
        reg = {"items": len(items),
               "baseline_correct": sum(b == g for b, g in zip(bp, rg)),
               "candidate_correct": sum(c == g for c, g in zip(cp, rg)),
               "losses": [i["id"] for i, b, c, g in zip(items, bp, cp, rg) if b == g and c != g]}
    decision, reasons = decide(base, cand, reg, costs)

    reg_bytes = regression.read_bytes() if regression.exists() else b""
    data_sha = sha256_bytes(json.dumps({"split_test_ids": split_status["test_ids_sha256"] if split_status["used"] else None,
                                        "regression_set": sha256_bytes(reg_bytes)}, sort_keys=True).encode())
    import sklearn

    return {
        "release_id": release_id,
        "created_at": datetime.now(UTC).isoformat(),
        "baseline_sha256": sha256_bytes(baseline_path.read_bytes()),
        "candidate_sha256": sha256_bytes(candidate_path.read_bytes()),
        "baseline_path": str(baseline_path),
        "candidate_path": str(candidate_path),
        "cost_matrix_sha256": cost_sha,
        "thresholds": costs.thresholds,
        "data_sha256": data_sha,
        "data": {"frozen_split": split_status, "regression_set": {"path": str(regression), "items": len(items),
                                                                  "sha256": sha256_bytes(reg_bytes)}},
        "env": {"python": platform.python_version(), "scikit_learn": sklearn.__version__, "platform": platform.platform()},
        "macro_f1": {"baseline": base["macro_f1"], "candidate": cand["macro_f1"]},
        "weighted_cost": {"baseline": base["weighted_cost"], "candidate": cand["weighted_cost"]},
        "per_class_errors": {"baseline": base["per_class_errors"], "candidate": cand["per_class_errors"]},
        "regression": reg,
        "decision": decision,
        "reasons": reasons,
    }


def damage(train_path: Path, out: Path, flip: str, to: str, seed: int) -> dict[str, Any]:
    """Retrain the baseline recipe with every `flip` training label replaced by `to`."""
    import joblib
    from insightpulse_modeling.baseline import BaselineConfig, BaselineSuite

    records = read_jsonl(train_path)
    flipped = sum(r.get(TASK) == flip for r in records)
    if not flipped:
        raise ValueError(f"no training records labelled {flip}")
    damaged = [{**r, TASK: to} if r.get(TASK) == flip else r for r in records]
    suite = BaselineSuite(BaselineConfig(tasks=(TASK,), seed=seed)).fit(damaged)
    out.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(suite, out)
    return {"out": str(out), "flipped_labels": flipped, "from": flip, "to": to, "seed": seed}


def build_regression(database: Path, out: Path) -> dict[str, Any]:
    rows = [r for r in load_feedback(database) if r["task"] == TASK]
    items = [{"id": r["id"], "text": r["text"], "gold_label": r["corrected_label"], "source": "review_queue",
              "adjudicated_at": r["created_at"], "note": r["note"]} for r in rows]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(i, sort_keys=True) + "\n" for i in items), encoding="utf-8")
    return {"out": str(out), "items": len(items)}


# ---------------------------------------------------------------- release records (M3)

RELEASES = Path("releases")
VOLATILE = ("created_at",)  # the only report fields allowed to differ on rerun


def _input(path: Path) -> dict[str, str]:
    return {"path": str(path), "sha256": sha256_bytes(path.read_bytes()) if path.exists() else None}


def _git_commit() -> str:
    import subprocess

    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def record_release(release_id: str, baseline: Path, candidate: Path, *, record: Path, regression: Path,
                   cost_path: Path, releases: Path = RELEASES, reports: Path = Path("reports")) -> dict[str, Any]:
    """Evaluate once and write the report plus everything needed to rerun it."""
    target = releases / f"{release_id}.json"
    if target.exists():
        raise FileExistsError(f"{target} already exists; release records are immutable")
    report = evaluate(baseline, candidate, record=record, regression=regression, cost_path=cost_path, release_id=release_id)
    report_path = reports / f"{release_id}.json"
    reports.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    spec = {
        "release_id": release_id,
        "recorded_at": report["created_at"],
        "git_commit": _git_commit(),
        "inputs": {
            "baseline": _input(baseline),
            "candidate": _input(candidate),
            "cost_matrix": _input(cost_path),
            "baseline_record": _input(record),
            "regression_set": _input(regression),
        },
        "data_sha256": report["data_sha256"],
        "test_split": report["data"]["frozen_split"],
        "env": report["env"],
        "decision": report["decision"],
        "report": {"path": str(report_path)},
        "rerun": f"python -m gate rerun --release {target}",
    }
    releases.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return spec


def _diff(a: Any, b: Any, path: str = "") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out: list[str] = []
        for key in sorted(set(a) | set(b)):
            if not path and key in VOLATILE:
                continue
            out += _diff(a.get(key), b.get(key), f"{path}.{key}" if path else key)
        return out
    return [] if a == b else [f"{path}: {a!r} != {b!r}"]


def rerun_release(release_file: Path, out: Path | None = None) -> dict[str, Any]:
    spec = json.loads(release_file.read_text(encoding="utf-8"))
    inputs = spec["inputs"]
    drift = [f"{name}: {info['path']} sha256 {_input(Path(info['path']))['sha256']} != recorded {info['sha256']}"
             for name, info in inputs.items() if _input(Path(info["path"]))["sha256"] != info["sha256"]]
    if drift:
        return {"release_id": spec["release_id"], "reproduced": False, "input_drift": drift, "differences": []}
    report = evaluate(Path(inputs["baseline"]["path"]), Path(inputs["candidate"]["path"]),
                      record=Path(inputs["baseline_record"]["path"]), regression=Path(inputs["regression_set"]["path"]),
                      cost_path=Path(inputs["cost_matrix"]["path"]), release_id=spec["release_id"])
    out = out or Path(spec["report"]["path"]).with_suffix(".rerun.json")
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    original = json.loads(Path(spec["report"]["path"]).read_text(encoding="utf-8"))
    differences = _diff(original, report)
    return {"release_id": spec["release_id"], "reproduced": not differences, "input_drift": [],
            "differences": differences, "decision": report["decision"], "rerun_report": str(out),
            "ignored_fields": list(VOLATILE)}


def main(argv: Iterable[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m gate", description="InsightPulse release gate")
    sub = parser.add_subparsers(dest="command", required=True)

    ev = sub.add_parser("evaluate")
    ev.add_argument("--baseline", required=True, type=Path)
    ev.add_argument("--candidate", required=True, type=Path)
    ev.add_argument("--out", required=True, type=Path)
    ev.add_argument("--release-id")
    ev.add_argument("--record", type=Path, default=baseline_check.RECORD)
    ev.add_argument("--regression-set", type=Path, default=REGRESSION_SET)
    ev.add_argument("--cost-matrix", type=Path, default=COST_MATRIX)
    ev.add_argument("--expect", choices=sorted(EXIT), help="exit 0 only if the decision equals this")

    dm = sub.add_parser("damage")
    dm.add_argument("--train", type=Path, default=Path("artifacts/benchmarks/cfpb-2019-01/train.jsonl"))
    dm.add_argument("--flip", required=True)
    dm.add_argument("--to", required=True)
    dm.add_argument("--seed", type=int, default=42)
    dm.add_argument("--out", required=True, type=Path)

    br = sub.add_parser("build-regression")
    br.add_argument("--database", required=True, type=Path)
    br.add_argument("--out", type=Path, default=REGRESSION_SET)

    rl = sub.add_parser("release")
    rl.add_argument("--id", required=True)
    rl.add_argument("--baseline", required=True, type=Path)
    rl.add_argument("--candidate", required=True, type=Path)
    rl.add_argument("--record", type=Path, default=baseline_check.RECORD)
    rl.add_argument("--regression-set", type=Path, default=REGRESSION_SET)
    rl.add_argument("--cost-matrix", type=Path, default=COST_MATRIX)

    rr = sub.add_parser("rerun")
    rr.add_argument("--release", required=True, type=Path)

    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command == "release":
        spec = record_release(args.id, args.baseline, args.candidate, record=args.record,
                              regression=args.regression_set, cost_path=args.cost_matrix)
        print(json.dumps({k: spec[k] for k in ("release_id", "decision", "rerun")}, indent=2))
        return
    if args.command == "rerun":
        result = rerun_release(args.release)
        print(json.dumps(result, indent=2))
        raise SystemExit(0 if result["reproduced"] else 1)
    if args.command == "damage":
        print(json.dumps(damage(args.train, args.out, args.flip, args.to, args.seed)))
        return
    if args.command == "build-regression":
        print(json.dumps(build_regression(args.database, args.out)))
        return

    release_id = args.release_id or args.out.stem
    report = evaluate(args.baseline, args.candidate, record=args.record, regression=args.regression_set,
                      cost_path=args.cost_matrix, release_id=release_id)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"release_id": release_id, "decision": report["decision"], "reasons": report["reasons"],
                      "macro_f1": report["macro_f1"], "weighted_cost": report["weighted_cost"], "out": str(args.out)}, indent=2))
    code = EXIT[report["decision"]]
    if args.expect:
        code = 0 if report["decision"] == args.expect else 1
        if code:
            print(f"expected {args.expect}, got {report['decision']}", file=sys.stderr)
    raise SystemExit(code)
