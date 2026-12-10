# InsightPulse release gate · status

Spec: Flagship Build/specs/SPEC-01-insightpulse-gate.md, using unittest and building on src/insightpulse_monitoring.

## Suite baseline (December 10, 2026, b97da1a, Python 3.13.13, scikit-learn 1.9.1, Node 24.19.0)

`make test` → Python `Ran 31 tests … OK`, JS `tests 5, pass 5, fail 0`. That makes 36 in total, which matches the historical claim. After M1: Python 36 tests OK, JS 5 pass.

## M1 · baseline reproduction: done against the frozen baseline

**Recorded baseline (frozen 2026-12-10, on Akwasi's decision):** the 2026-10-07 cfpb-2019-01 rebuild, 6,488 train / 792 validation / 843 test. gate/baseline_split.json holds its 843 sorted test IDs, file sha256 values, test-ID digest (609b2d92…), the model sha256 (5e69ec15…) and the recorded scores. Complaint text stays Git-ignored. This split **replaces** two earlier ones, neither of which is available any more:
- The original 2026-09-07 split (6,491 / 789 / 843, macro-F1 0.6419). Its files were never kept.
- The 805-case FOIA archive rebuild (6,203 / 759 / 805, 0.639 / 0.648) described in ~/Downloads/resume-metrics/RESULTS.md. Its artifacts/benchmarks/cfpb folder is gone. The only CFPB archives on disk cover 2023–2024, not January 2019, so it cannot be rebuilt locally.

| Measurement on the frozen split | macro-F1 | Check |
|---|---:|---|
| Committed models/cfpb-aspect.joblib | 0.6416 | equals the record within 1e-9 and is inside 0.639–0.648 |
| Seed-42 retrain on train.jsonl | 0.6439 | equals the record within 0.002 and is inside 0.639–0.648 |

`make m1` also fails if the split files, the test IDs or the model file differ from the record. Verified December 10, 2026 at 9552eaf (clean tree, Python 3.13.13, scikit-learn 1.9.1): passed, no failed checks. reports/env.json and reports/m1-baseline.json hold the run. `make test`: Python 39 OK, JS 5/5. The committed model was pickled with scikit-learn 1.9.0 and loads with InconsistentVersionWarning under 1.9.1.

Claim wording from now on: macro-F1 0.6416 (committed model) / 0.6439 (retrain) on an 843-example held-out CFPB test split, rebuilt 2026-10-07. Do not cite 0.642 or 805 as reproducible.

Next: M2, the regression set from adjudicated corrections and a cost-matrix two-model gate built on continuous_eval.py.
