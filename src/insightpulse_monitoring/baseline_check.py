"""Gate M1: reproduce the aspect baseline and record exactly which split and environment produced it.

The recorded baseline is gate/baseline_split.json: the 2026-10-07 cfpb-2019-01 rebuild, frozen on
2026-12-10 because the original 2026-09-07 split and the 805-case archive rebuild are no longer
available. M1 passes only when:
  * the local split is that split (file hashes and the sorted test-ID digest match the record);
  * the committed models/cfpb-aspect.joblib is the recorded file and reproduces its macro-F1;
  * a fresh seed-42 retrain reproduces its recorded macro-F1 within RETRAIN_TOLERANCE;
  * both scores stay inside the historical 0.639-0.648 band.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import tempfile
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

BAND = (0.639, 0.648)
RECORD = Path("gate/baseline_split.json")
COMMITTED_TOLERANCE = 1e-9  # same file, same inputs: the score must not move
RETRAIN_TOLERANCE = 0.002  # refits may drift slightly across scikit-learn/BLAS versions
SPLITS = ("train", "validation", "test")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def split_identity(data_dir: Path) -> dict[str, Any]:
    sizes, hashes = {}, {}
    for name in SPLITS:
        path = data_dir / f"{name}.jsonl"
        sizes[name] = len(read_jsonl(path))
        hashes[name] = sha256(path)
    test_ids = sorted(str(r["id"]) for r in read_jsonl(data_dir / "test.jsonl"))
    return {
        "data_dir": str(data_dir),
        "split_sizes": sizes,
        "file_sha256": hashes,
        "test_ids_sha256": hashlib.sha256("\n".join(test_ids).encode()).hexdigest(),
    }


def within_band(score: float, band: tuple[float, float] = BAND) -> bool:
    return band[0] <= score <= band[1]


def load_record(path: Path = RECORD) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def classify(record: dict[str, Any], identity: dict[str, Any], model_sha256: str,
             committed_f1: float, retrained_f1: float) -> dict[str, Any]:
    checks = {
        "split_sizes_match": identity["split_sizes"] == record["split_sizes"],
        "split_files_match": identity["file_sha256"] == record["file_sha256"],
        "test_ids_match": identity["test_ids_sha256"] == record["test_ids_sha256"],
        "model_file_matches": model_sha256 == record["model_sha256"],
        "committed_reproduces": abs(committed_f1 - record["committed_macro_f1"]) <= COMMITTED_TOLERANCE,
        "retrained_reproduces": abs(retrained_f1 - record["retrained_macro_f1"]) <= RETRAIN_TOLERANCE,
        "committed_in_band": within_band(committed_f1),
        "retrained_in_band": within_band(retrained_f1),
    }
    return {
        "band": list(BAND),
        "baseline_record": record["name"],
        "recorded": {k: record[k] for k in ("committed_macro_f1", "retrained_macro_f1")},
        "tolerances": {"committed": COMMITTED_TOLERANCE, "retrained": RETRAIN_TOLERANCE},
        "checks": checks,
        "passed": all(checks.values()),
    }


def ids_digest(ids: list[str]) -> str:
    return hashlib.sha256("\n".join(sorted(ids)).encode()).hexdigest()


def environment() -> dict[str, Any]:
    import sklearn

    def git(*args: str) -> str:
        try:
            return subprocess.check_output(["git", *args], text=True, stderr=subprocess.DEVNULL).strip()
        except (OSError, subprocess.CalledProcessError):
            return "unknown"

    return {
        "recorded_at": datetime.now(UTC).isoformat(),
        "python": platform.python_version(),
        "scikit_learn": sklearn.__version__,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "git_commit": git("rev-parse", "HEAD"),
        "git_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
    }


def measure(data_dir: Path, model_path: Path, seed: int) -> dict[str, Any]:
    import joblib
    from insightpulse_modeling.baseline import BaselineConfig, BaselineSuite
    from insightpulse_modeling.evaluation import evaluate_task

    test = read_jsonl(data_dir / "test.jsonl")
    texts = [str(r["text"]) for r in test]
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        committed = joblib.load(model_path)
    committed_eval = evaluate_task(test, committed.predict(texts), "aspect")
    retrained = BaselineSuite(BaselineConfig(tasks=("aspect",), seed=seed)).fit(read_jsonl(data_dir / "train.jsonl"))
    retrained_eval = evaluate_task(test, retrained.predict(texts), "aspect")
    return {
        "committed": {
            "model_path": str(model_path),
            "model_sha256": sha256(model_path),
            "examples": committed_eval["examples"],
            "macro_f1": committed_eval["macro_f1"],
            "accuracy": committed_eval["accuracy"],
            "load_warnings": sorted({str(w.message).split(".")[0] for w in caught}),
        },
        "retrained": {
            "seed": seed,
            "config": retrained.metadata()["config"],
            "examples": retrained_eval["examples"],
            "macro_f1": retrained_eval["macro_f1"],
            "accuracy": retrained_eval["accuracy"],
        },
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Reproduce the CFPB aspect baseline (gate M1)")
    parser.add_argument("--data-dir", type=Path, default=Path("artifacts/benchmarks/cfpb-2019-01"))
    parser.add_argument("--model", type=Path, default=Path("models/cfpb-aspect.joblib"))
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--reports", type=Path, default=Path("reports"))
    parser.add_argument("--record", type=Path, default=RECORD)
    args = parser.parse_args(argv)

    missing = [str(args.data_dir / f"{n}.jsonl") for n in SPLITS if not (args.data_dir / f"{n}.jsonl").exists()]
    if missing:
        print(json.dumps({"status": "split_missing", "missing": missing}))
        raise SystemExit(3)

    record = load_record(args.record)
    if ids_digest(record["test_ids"]) != record["test_ids_sha256"]:
        print(json.dumps({"status": "record_corrupt", "record": str(args.record)}))
        raise SystemExit(4)
    identity = split_identity(args.data_dir)
    metrics = measure(args.data_dir, args.model, args.seed)
    verdict = classify(record, identity, metrics["committed"]["model_sha256"],
                       metrics["committed"]["macro_f1"], metrics["retrained"]["macro_f1"])
    env = environment()
    report = {"env": env, "split": identity, **metrics, **verdict}

    args.reports.mkdir(parents=True, exist_ok=True)
    (args.reports / "env.json").write_text(json.dumps(env, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (args.reports / "m1-baseline.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "passed": verdict["passed"],
        "baseline": record["name"],
        "split_sizes": identity["split_sizes"],
        "committed_macro_f1": round(metrics["committed"]["macro_f1"], 4),
        "retrained_macro_f1": round(metrics["retrained"]["macro_f1"], 4),
        "failed_checks": [k for k, ok in verdict["checks"].items() if not ok],
    }, indent=2))
    if not verdict["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
