"""Gate M1: reproduce the aspect baseline and record exactly which split and environment produced it.

Two measurements on the same held-out split:
  * committed: the shipped models/cfpb-aspect.joblib, unchanged
  * retrained: a fresh seed-42 fit on the split's train.jsonl
Both must fall inside the archive-rebuild band. The original 2026-09-07 run (0.6419 on 843) is
reported as reproduced only if the split matches its recorded sizes and the committed model
scores it exactly; otherwise the split is labelled as a later rebuild.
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
ORIGINAL_RUN = {
    "date": "2026-09-07",
    "split_sizes": {"train": 6491, "validation": 789, "test": 843},
    "macro_f1": 0.6419006529601639,
}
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
        "matches_original_sizes": sizes == ORIGINAL_RUN["split_sizes"],
    }


def within_band(score: float, band: tuple[float, float] = BAND) -> bool:
    return band[0] <= score <= band[1]


def classify(identity: dict[str, Any], committed_f1: float, retrained_f1: float) -> dict[str, Any]:
    original = identity["matches_original_sizes"] and abs(committed_f1 - ORIGINAL_RUN["macro_f1"]) < 1e-9
    checks = {"committed_in_band": within_band(committed_f1), "retrained_in_band": within_band(retrained_f1)}
    return {
        "band": list(BAND),
        "checks": checks,
        "passed": all(checks.values()),
        "original_843_run_reproduced": original,
        "split_label": "original 2026-09-07 split" if original else "later rebuild; original split not identified",
    }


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
    args = parser.parse_args(argv)

    missing = [str(args.data_dir / f"{n}.jsonl") for n in SPLITS if not (args.data_dir / f"{n}.jsonl").exists()]
    if missing:
        print(json.dumps({"status": "split_missing", "missing": missing}))
        raise SystemExit(3)

    identity = split_identity(args.data_dir)
    metrics = measure(args.data_dir, args.model, args.seed)
    verdict = classify(identity, metrics["committed"]["macro_f1"], metrics["retrained"]["macro_f1"])
    env = environment()
    report = {"env": env, "split": identity, "original_run": ORIGINAL_RUN, **metrics, **verdict}

    args.reports.mkdir(parents=True, exist_ok=True)
    (args.reports / "env.json").write_text(json.dumps(env, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (args.reports / "m1-baseline.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "passed": verdict["passed"],
        "split": verdict["split_label"],
        "split_sizes": identity["split_sizes"],
        "committed_macro_f1": round(metrics["committed"]["macro_f1"], 4),
        "retrained_macro_f1": round(metrics["retrained"]["macro_f1"], 4),
        "original_843_run_reproduced": verdict["original_843_run_reproduced"],
    }, indent=2))
    if not verdict["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
