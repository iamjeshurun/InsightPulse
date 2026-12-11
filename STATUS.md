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

## M2 · gate: done locally; CI gates on the real frozen split

`python -m gate evaluate --baseline M --candidate M --out reports/<release_id>.json` scores both models on the frozen 843-complaint split and on gate/regression_set.jsonl. The report has the fields listed in the spec (release_id, the three sha256 values, thresholds, data_sha256, env, macro_f1, weighted_cost, per_class_errors, decision, reasons). The decision is driven by gate/cost_matrix.yaml: missed fraud_security costs 5, missed account_access costs 3, a false fraud alarm costs 2, every other confusion costs 1, and the rationale is in the file. A candidate is blocked if mean cost per complaint rises by more than 0.005, if errors on a class whose miss cost is at least 3 rise by more than 2, or if the candidate gets wrong any regression item the baseline got right. Macro-F1 is reported but never decides. The decision is inconclusive only when no copy of the split matches the record and the regression set is empty. continuous_eval.py gains `load_feedback()`, which `python -m gate build-regression --database DB` uses; its existing CLI and agreement check are unchanged.

**Committed test split (Akwasi's decision, 2026-12-10).** gate/data/cfpb-2019-01-test.jsonl is the frozen test file byte-for-byte. Its sha256 (84815bbb…) and test-ID digest match gate/baseline_split.json, and gate/data/README.md records the source, the CC0 license and the redaction. The repository is public, so these 843 CFPB narratives are now public there too; they were already public at CFPB. Train and validation stay Git-ignored. The gate uses the full local split when present; otherwise it uses the committed copy, and only if it matches the record.

Verified December 10, 2026 (Python 3.13.13, scikit-learn 1.9.1):
- `make m2` passed. The baseline against itself gives **pass** (macro-F1 0.6416, weighted cost 0.4650). A candidate retrained with all 318 fraud_security training labels flipped to other gives **block** (macro-F1 0.5726, weighted cost 0.5445; fraud_security errors 24 → 44). Reports: reports/m2-self.json and reports/m2-fraud-flipped.json.
- Simulated CI, with the local split moved away: the self-gate gives **pass** using gate/data/cfpb-2019-01-test.jsonl.
- `make test`: Python 52 OK, JS 5/5.
- .github/workflows/gate.yml runs the gate unit tests, then a self-gate that must pass, then the PR's model against the base branch's model. Anything but pass fails the job.

Gaps:
- **The regression set is empty.** The only stored correction is a single row in artifacts/preview.db from 2026-10-07: "overdraft fee … interest" corrected from fees_interest to account_access. It looks like a demo, and nobody has adjudicated it, so it is not committed.
- The flipped-label candidate also lowers macro-F1, so it does not yet show the M4 trap, where macro-F1 rises while cost rises. A unit test shows the gate blocking a case where macro-F1 rises and fraud errors rise.

Next: M3 (the r001 release record and rerun).

## M3 · reproducible release decision: done

`python -m gate release --id ID --baseline M --candidate M` evaluates once and writes reports/ID.json and releases/ID.json. The release file records the path and sha256 of every input (both models, cost matrix, baseline record, regression set), the data digest, env, git commit, decision and rerun command. Release files are immutable: recording an existing ID fails. `python -m gate rerun` (`make m3 RELEASE=ID`) refuses to run if any input hash has drifted. It re-evaluates, writes reports/ID.rerun.json (Git-ignored) and diffs against the recorded report, ignoring only `created_at`. The gate now prefers the committed test copy over the local split, so a report reruns identically on machines without artifacts/.

**r001** is the shipped models/cfpb-aspect.joblib (sha256 5e69ec15…) gated against itself on the frozen split → **pass** (macro-F1 0.6416, weighted cost 0.4650). It was recorded at 3139d6b.

Verified December 10, 2026: `make m3 RELEASE=r001` gives `reproduced: true, differences: []`, both with the local split present and with it moved away. `make m2` still passes. `make test`: Python 53 OK, JS 5/5.

Limits: env is part of the compared report, so a rerun with a different Python or scikit-learn, or on another OS, shows up as a difference rather than passing silently. That is why m3 is not in CI. r001 is a self-gate that establishes the shipped model as the first release; a candidate-versus-baseline release is M4's trap candidate.

Next: M4 (trap candidate and audit protocol). That needs the 600-label human audit before any claim.

## Day 5 · restore drill: done

`make restore-drill` (scripts/restore_drill.py, Docker) builds the image and starts a source container on a fresh volume. It seeds that container through the public API with analyses of the first 80 frozen-split complaints, plus 15 aspect corrections (the CFPB issue-field label for the first 15 the model got wrong). The backup step takes a SQLite online backup of the live database, the served model files and the INSIGHTPULSE_* config, and writes a sha256 manifest. The drill then deletes the source container and volume and restores into a new container and volume from the backup alone, with models mounted from the backup. It checks: integrity_check; identical analysis IDs, predictions and model version; identical correction rows and correction-ID digest; identical continuous-eval agreement; identical review-queue size (aspect confidence below 0.40); and that re-analysing the same texts reproduces the stored predictions exactly. continuous_eval's report now includes `feedback_ids_sha256`; it is null for older feedback tables that have no id column, and the CLI is otherwise unchanged.

Verified December 10, 2026 on Docker Desktop (macOS, Apple silicon). Three consecutive runs passed all 8 checks: 80 analyses, 15 corrections, a review queue of 23. Last run: backup 0.44 s, restore to ready 4.27 s, image build 53 s (the earlier runs took 3.13–4.43 s to restore). These are single-host Docker timings for a small seeded database, not production RTO/RPO figures. reports/restore-drill.json holds the last run. `make test`: Python 53 OK, JS 5/5.

Not covered: corrupted-backup and schema-mismatch drills (the Cloud DR spec), backups on a schedule, and off-host storage.

## Release endpoint for the canary (SPEC-01 interface)

`GET /release/current` → `{release_id, model_sha256}`, where release_id comes from INSIGHTPULSE_RELEASE_ID (default "unreleased") and the sha256 is of the aspect model file. Every response carries `X-Model-Release`. `FAULT=errors:<rate>` or `FAULT=latency:<ms>` is test-only fault injection for canary drills; it applies only to /api/v1/analyze* and is off unless set. `make test`: Python 57 OK, JS 5/5.

## Seeded canary faults

With `FAULT_SEED` set, whether a request hits `FAULT=errors:<rate>` depends only on (seed, X-Request-ID). Paired canary replays that send the same request IDs therefore see exactly the same faults. Without a seed the fault is random, as before. `make test`: Python 62 OK, JS 5/5.

## M4 · trap candidate: done on development data; audit still required

`make m4` (src/insightpulse_monitoring/trap.py) writes reports/trap_candidate.md and .json. The protocol is in the module docstring. Candidates vary regularization C over {1, 2, 4} and a class-weight multiplier on fraud_security and account_access over {1, 0.75, 0.5}, and are selected on **validation only**. Rule: validation macro-F1 must be above the shipped model's and validation weighted cost above it too; the largest cost rise wins. A first C=1-only grid found no eligible candidate and is recorded in the report.

Result on the frozen 843-complaint split (December 11, 2026), for the chosen candidate (C=2, ×0.5 on the costly classes):

| | shipped | trap |
|---|---:|---:|
| macro-F1 | 0.6416 | 0.6458 |
| weighted cost | 0.4650 | 0.4686 |
| fraud_security errors (of 44) | 24 | 29 |
| account_access errors (of 53) | 19 | 25 |
| wrong and auto-accepted (95% Wilson) | 86/843 (0.083–0.124) | 114/843 (0.114–0.160) |

**The macro-F1-only gate passes it; the cost gate blocks it** on the fraud_security and account_access error rises. Paired bootstrap (2,000 resamples), candidate minus shipped:
- Weighted cost: +0.0036, 95% interval −0.0308 to +0.0415. This includes 0, so the mean-cost rise alone is not conclusive.
- Wrong-and-auto-accepted share: +0.0332, 95% interval +0.0178 to +0.0498.

Not done: the blind 600-complaint audit from a later window, which SPEC-01 requires before any claim about real traffic; prespecifying a harm margin against audit labels; and routing-threshold comparisons at equal review capacity. `make test`: Python 65 OK, JS 5/5.

## Claims recheck

The committed linear model reproduced **0.641586922337 macro-F1** on the frozen 843-example replacement holdout across eight classes. File SHA-256 hashes and the sorted IDs match the manifest. scikit-learn 1.9.1 warned that the estimators were serialized under 1.9.0.

The original experiment documents 0.6419 for the linear baseline and 0.561, 0.549 and 0.564 for the three transformer runs. Those numbers support a historical, split-specific claim. The current frozen split is a replacement with different data provenance. The accessible repository, local artifact search and GitHub release/artifact listings did not provide the original split or all three checkpoints or per-example predictions for rescoring on a common split. Current head-to-head comparison remains unverified. Keep “outperformed three tested transformers on the original CFPB split” as a historical claim.

For the 0.43 ms inference claim, timing held for idle machine.

Accuracy-only command and result from this session. Create the temporary script with the contents below, then run `PYTHONPATH=src OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /private/tmp/codex-insight-claims-venv/bin/python /private/tmp/codex-insight-accuracy.py` with Python 3.13 and scikit-learn 1.9.1.

```python
from pathlib import Path
from hashlib import sha256
import json
import joblib
from insightpulse_modeling.evaluation import evaluate_task
manifest = json.loads(Path("gate/baseline_split.json").read_text())
test = Path(manifest["committed_test_path"])
model = Path("models/cfpb-aspect.joblib")
assert sha256(test.read_bytes()).hexdigest() == manifest["file_sha256"]["test"]
assert sha256(model.read_bytes()).hexdigest() == manifest["model_sha256"]
rows = [json.loads(line) for line in test.read_text().splitlines()]
assert sorted(row["id"] for row in rows) == manifest["test_ids"]
assert len({row["aspect"] for row in rows}) == 8
score = evaluate_task(rows, joblib.load(model).predict([row["text"] for row in rows]), "aspect")["macro_f1"]
assert abs(score - manifest["committed_macro_f1"]) < 1e-9
print(f"{len(rows)} rows, 8 classes, matching split/model hashes and sorted IDs, macro-F1 {score:.12f}")
```

Result: exit 0 — 843 rows, 8 classes, matching split/model hashes and sorted IDs, macro-F1 0.641586922337.

## December 11 · Cloud comparison audit

[PR #11](https://github.com/iamjeshurun/InsightPulse/pull/11) records the historical September comparison and a cloud reproduction of the linear score on the frozen October holdout. The [release gate](https://github.com/iamjeshurun/InsightPulse/actions/runs/48722554465) confirmed macro-F1 0.6415869223369447 on that holdout. A new four-way comparison requires the original split and transformer checkpoints or aligned predictions.

## Corrupt-backup drill: done (December 11, 2026)

`make corrupt-backup-drill` (scripts/corrupt_backup_drill.py, Docker):
1. Seeds batch A (40 analyses, 8 corrections) and takes a verified backup b1: SQLite online backup, models and config, with a sha256 manifest.
2. Seeds batch B (40 analyses, 7 corrections) and takes b2.
3. Overwrites one 4 KiB page in the middle of b2's database. The size is unchanged and the manifest still holds the original hashes.
4. Destroys the source container and volume.

Recovery checks backups newest first against their manifests, refuses b2 and restores b1 into a clean container and volume. Passed, with every check true:
- b2 refused (insightpulse.db hash mismatch), fallback to b1;
- integrity_check ok;
- analysis IDs and predictions, correction rows and their ID digest, review-queue size and model version all equal the state captured when b1 was taken.

The loss is explicit: 40 analyses and 7 corrections (IDs listed in reports/corrupt-backup-drill.json), everything after b1. Detect + restore took 6.1 s. The host load average was 9–15 during the run, from other containers. Timings are local Docker on a loaded Mac, not production RTO.

**A naive restore of the corrupt b2 passes the API's own readiness check** (/ready answers), but /api/v1/analytics/summary returns 500 and `PRAGMA integrity_check` reports a corrupt b-tree page. A readiness probe alone would have put a broken database into service. Verify backups by manifest (and integrity_check) before restoring.
