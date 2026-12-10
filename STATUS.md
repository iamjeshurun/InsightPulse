# InsightPulse release gate · status

Spec: Flagship Build/specs/SPEC-01-insightpulse-gate.md, using unittest and building on src/insightpulse_monitoring.

## Suite baseline (December 10, 2026, b97da1a, Python 3.13.13, scikit-learn 1.9.1, Node 24.19.0)

`make test` → Python `Ran 31 tests … OK`, JS `tests 5, pass 5, fail 0`. That makes 36 in total, which matches the historical claim. After M1: Python 36 tests OK, JS 5 pass.

## M1 · baseline reproduction: partially met

`make m1` passes: `python -m insightpulse_monitoring.baseline_check` writes reports/env.json and reports/m1-baseline.json (run at c5257d0, clean tree).

| Measurement on local split (843 test) | macro-F1 | In 0.639–0.648 band |
|---|---:|---|
| Committed models/cfpb-aspect.joblib (sha256 5e69ec15…) | 0.6416 | yes |
| Seed-42 retrain on local train.jsonl | 0.6439 | yes |

What is **not** established:
- **The exact original 843-example split was not located.** The only local split is artifacts/benchmarks/cfpb-2019-01 (Git-ignored), rebuilt on 2026-10-07 with 6,488 train / 792 validation / 843 test. The 2026-09-07 benchmark recorded 6,491 / 789 / 843. The committed model scores 0.6416 on this split, not the recorded 0.641901. So this is a later CFPB rebuild with the same test count, and the 0.642 run is not reproduced. The test ID digest (609b2d92…) is recorded so that this rebuild can be recognized later.
- **The 805-case archive rebuild named in the spec does not exist anywhere in the repo.** The band is applied to the 843 rebuild instead.
- The committed model was pickled with scikit-learn 1.9.0 and loads with 1.9.1, which raises InconsistentVersionWarning (recorded in the report).

Next: decide whether to freeze this rebuild as the new recorded baseline (by committing its test IDs) or to recover the original split. Then M2: regression set from adjudicated corrections, plus a cost matrix and two-model evaluation built on continuous_eval.py.
