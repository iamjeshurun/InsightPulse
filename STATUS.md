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

## M2 · gate: works locally; CI runs on synthetic and committed data only

`python -m gate evaluate --baseline M --candidate M --out reports/<release_id>.json` scores both models on the frozen split and on gate/regression_set.jsonl. The report has the fields listed in the spec (release_id, the three sha256 values, thresholds, data_sha256, env, macro_f1, weighted_cost, per_class_errors, decision, reasons). The decision is driven by gate/cost_matrix.yaml: missed fraud_security costs 5, missed account_access costs 3, a false fraud alarm costs 2, every other confusion costs 1, and the rationale is in the file. A candidate is blocked if mean cost per complaint rises by more than 0.005, if errors on a class whose miss cost is at least 3 rise by more than 2, or if the candidate gets wrong any regression item the baseline got right. Macro-F1 is reported but never decides. The decision is inconclusive when the split is missing or differs from the record and the regression set is empty. continuous_eval.py gains `load_feedback()`, which `python -m gate build-regression --database DB` uses; its existing CLI and agreement check are unchanged.

Verified December 10, 2026 (Python 3.13.13, scikit-learn 1.9.1):
- `make m2` passed. The baseline against itself gives **pass** (macro-F1 0.6416, weighted cost 0.4650). A candidate retrained with all 318 fraud_security training labels flipped to other gives **block** (macro-F1 0.5726, weighted cost 0.5445; fraud_security errors 24 → 44). Reports: reports/m2-self.json and reports/m2-fraud-flipped.json.
- `make test`: Python 50 OK (11 new gate tests), JS 5/5.

Gaps, stated plainly:
- **The regression set is empty.** The only stored correction is a single row in artifacts/preview.db from 2026-10-07: "overdraft fee … interest" corrected from fees_interest to account_access. It looks like a demo, and nobody has adjudicated it, so it is not committed. The builder is tested on a synthetic database.
- **CI cannot see the frozen split** (complaint text is Git-ignored). .github/workflows/gate.yml runs the gate unit tests, which include a synthetic end-to-end pass/block check, and then gates the PR's committed model against the base branch's model on the regression set. Today that returns inconclusive, which CI reports as a warning rather than a failure. For a real-data gate in CI, either commit the 843 test texts (CFPB narratives are CC0) or populate the regression set.
- The flipped-label candidate also lowers macro-F1, so it does not yet show the M4 trap, where macro-F1 rises while cost rises. A unit test shows the gate blocking a case where macro-F1 rises and fraud errors rise.

Next: decide the CI data question, then M3 (the r001 release record and rerun).
