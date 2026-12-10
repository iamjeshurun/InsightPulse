"""Release gate logic. Data here is synthetic; the real-data run is `make m2` (needs the local split)."""
import json
import os
import random
import sqlite3
import tempfile
import unittest
from pathlib import Path

import joblib

from insightpulse_modeling.baseline import BaselineConfig, BaselineSuite
from insightpulse_monitoring import baseline_check, gate

ROOT = Path(__file__).resolve().parents[1]
WORDS = {
    "fraud_security": ["fraud", "stolen", "identity", "unauthorized", "scam"],
    "account_access": ["locked", "login", "password", "frozen", "access"],
    "fees_interest": ["fee", "interest", "overdraft", "charge", "rate"],
    "payments": ["payment", "transfer", "wire", "deposit", "sent"],
}


def synthetic(n_per_class: int, seed: int) -> list[dict]:
    rng = random.Random(seed)
    rows = []
    for label, words in WORDS.items():
        for i in range(n_per_class):
            text = " ".join(rng.choice(words) for _ in range(4)) + f" case {rng.randint(0, 10**6)}"
            rows.append({"id": f"{label}-{seed}-{i}", "text": text, "aspect": label})
    rng.shuffle(rows)
    return rows


class CostMatrixTests(unittest.TestCase):
    def setUp(self):
        self.costs, self.sha = gate.CostMatrix.load(ROOT / "gate/cost_matrix.yaml")

    def test_correct_is_free_and_highest_matching_rule_wins(self):
        self.assertEqual(self.costs.cost("payments", "payments"), 0)
        self.assertEqual(self.costs.cost("payments", "other"), 1)
        self.assertEqual(self.costs.cost("fraud_security", "other"), 5)
        self.assertEqual(self.costs.cost("account_access", "fraud_security"), 3)
        self.assertEqual(self.costs.cost("payments", "fraud_security"), 2)
        self.assertEqual(len(self.sha), 64)

    def test_costly_classes(self):
        self.assertEqual(self.costs.miss_cost("fraud_security"), 5)
        self.assertEqual(self.costs.miss_cost("account_access"), 3)
        self.assertEqual(self.costs.miss_cost("payments"), 2)

    def test_score_counts_errors_and_mean_cost(self):
        s = gate.score(["fraud_security", "payments"], ["other", "payments"], self.costs)
        self.assertEqual(s["weighted_cost"], 2.5)
        self.assertEqual(s["per_class_errors"]["fraud_security"], {"examples": 1, "errors": 1, "cost": 5.0, "confused_with": {"other": 1}})


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.costs, _ = gate.CostMatrix.load(ROOT / "gate/cost_matrix.yaml")

    def test_identical_results_pass(self):
        s = gate.score(["payments", "fraud_security"], ["payments", "fraud_security"], self.costs)
        self.assertEqual(gate.decide(s, s, None, self.costs), ("pass", []))

    def test_costly_class_errors_block_even_if_macro_f1_rises(self):
        pairs = [("payments", "fees_interest"), ("credit_reporting", "debt_collection"), ("loan_servicing", "other")]
        gold, base_pred, cand_pred = ["fraud_security"] * 3, ["fraud_security"] * 3, ["payments"] * 3
        for a, b in pairs:
            for x, y in ((a, b), (b, a)):
                gold += [x] * 30
                base_pred += [x] * 15 + [y] * 15  # baseline confuses half of each common pair
                cand_pred += [x] * 30
        base, cand = gate.score(gold, base_pred, self.costs), gate.score(gold, cand_pred, self.costs)
        self.assertGreater(cand["macro_f1"], base["macro_f1"])
        decision, reasons = gate.decide(base, cand, None, self.costs)
        self.assertEqual(decision, "block")
        self.assertTrue(any("fraud_security errors rose 0 -> 3" in r for r in reasons), reasons)

    def test_regression_loss_blocks(self):
        empty = gate.score([], [], self.costs)
        reg = {"items": 1, "baseline_correct": 1, "candidate_correct": 0, "losses": ["fb-1"]}
        self.assertEqual(gate.decide(empty, empty, reg, self.costs)[0], "block")

    def test_no_data_is_inconclusive(self):
        empty = gate.score([], [], self.costs)
        self.assertEqual(gate.decide(empty, empty, None, self.costs)[0], "inconclusive")


class EndToEndTests(unittest.TestCase):
    """Synthetic split + record: baseline vs itself passes, a fraud-flipped candidate is blocked."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.root = root
        split = root / "split"
        split.mkdir()
        for name, rows in {"train": synthetic(40, 1), "validation": synthetic(5, 2), "test": synthetic(25, 3)}.items():
            (split / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        identity = baseline_check.split_identity(split)
        cls.record = root / "record.json"
        cls.record.write_text(json.dumps({"name": "synthetic", "data_dir": str(split), **identity}), encoding="utf-8")
        cls.baseline = root / "baseline.joblib"
        joblib.dump(BaselineSuite(BaselineConfig(tasks=("aspect",), seed=42)).fit(synthetic(40, 1)), cls.baseline)
        cls.damaged = root / "damaged.joblib"
        info = gate.damage(split / "train.jsonl", cls.damaged, "fraud_security", "payments", 42)
        assert info["flipped_labels"] == 40

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_gate(self, candidate, regression=None):
        return gate.evaluate(self.baseline, candidate, record=self.record,
                             regression=regression or self.root / "none.jsonl",
                             cost_path=ROOT / "gate/cost_matrix.yaml", release_id="t")

    def test_baseline_against_itself_passes(self):
        report = self.run_gate(self.baseline)
        self.assertEqual(report["decision"], "pass", report["reasons"])
        self.assertTrue(report["data"]["frozen_split"]["used"])
        for key in ("release_id", "baseline_sha256", "candidate_sha256", "cost_matrix_sha256", "thresholds",
                    "data_sha256", "env", "macro_f1", "weighted_cost", "per_class_errors", "decision", "reasons"):
            self.assertIn(key, report)

    def test_fraud_flipped_candidate_is_blocked(self):
        report = self.run_gate(self.damaged)
        self.assertEqual(report["decision"], "block")
        self.assertGreater(report["weighted_cost"]["candidate"], report["weighted_cost"]["baseline"])

    def test_mismatched_split_without_regression_set_is_inconclusive(self):
        tampered = self.root / "tampered.json"
        rec = json.loads(self.record.read_text())
        tampered.write_text(json.dumps({**rec, "test_ids_sha256": "0" * 64}))
        report = gate.evaluate(self.baseline, self.baseline, record=tampered, regression=self.root / "none.jsonl",
                               cost_path=ROOT / "gate/cost_matrix.yaml", release_id="t")
        self.assertEqual(report["decision"], "inconclusive")
        self.assertFalse(report["data"]["frozen_split"]["used"])

    def test_committed_test_copy_is_used_when_local_split_is_absent(self):
        rec = json.loads(self.record.read_text())
        copy = self.root / "committed-test.jsonl"
        copy.write_bytes((Path(rec["data_dir"]) / "test.jsonl").read_bytes())
        moved = self.root / "moved.json"
        moved.write_text(json.dumps({**rec, "data_dir": str(self.root / "absent"), "committed_test_path": str(copy)}))
        report = gate.evaluate(self.baseline, self.damaged, record=moved, regression=self.root / "none.jsonl",
                               cost_path=ROOT / "gate/cost_matrix.yaml", release_id="t")
        self.assertEqual(report["data"]["frozen_split"]["source"], str(copy))
        self.assertEqual(report["decision"], "block")
        copy.write_bytes(copy.read_bytes() + b"\n" + copy.read_bytes().splitlines(keepends=True)[0])
        tampered = gate.evaluate(self.baseline, self.baseline, record=moved, regression=self.root / "none.jsonl",
                                 cost_path=ROOT / "gate/cost_matrix.yaml", release_id="t")
        self.assertEqual(tampered["decision"], "inconclusive")

    def test_release_record_reruns_identically_and_detects_input_drift(self):
        releases, reports = self.root / "releases", self.root / "reports"
        regression = self.root / "none.jsonl"
        spec = gate.record_release("r-test", self.baseline, self.damaged, record=self.record, regression=regression,
                                   cost_path=ROOT / "gate/cost_matrix.yaml", releases=releases, reports=reports)
        self.assertEqual(spec["decision"], "block")
        release_file = releases / "r-test.json"
        with self.assertRaises(FileExistsError):
            gate.record_release("r-test", self.baseline, self.damaged, record=self.record, regression=regression,
                                cost_path=ROOT / "gate/cost_matrix.yaml", releases=releases, reports=reports)
        result = gate.rerun_release(release_file)
        self.assertTrue(result["reproduced"], result["differences"])
        self.assertEqual(result["ignored_fields"], ["created_at"])

        report_path = Path(spec["report"]["path"])
        original = json.loads(report_path.read_text())
        report_path.write_text(json.dumps({**original, "weighted_cost": {"baseline": 0, "candidate": 0}}))
        self.assertFalse(gate.rerun_release(release_file)["reproduced"])
        report_path.write_text(json.dumps(original))

        moved = json.loads(release_file.read_text())
        moved["inputs"]["candidate"]["sha256"] = "0" * 64
        drifted = self.root / "drifted.json"
        drifted.write_text(json.dumps(moved))
        result = gate.rerun_release(drifted)
        self.assertFalse(result["reproduced"])
        self.assertTrue(result["input_drift"][0].startswith("candidate:"))

    def test_regression_set_built_from_review_queue_feeds_the_gate(self):
        db = self.root / "feedback.db"
        con = sqlite3.connect(db)
        con.executescript("""
            CREATE TABLE analyses (id TEXT PRIMARY KEY, text TEXT, source TEXT, product TEXT, created_at TEXT,
                                   model_version TEXT, predictions TEXT);
            CREATE TABLE feedback (id TEXT PRIMARY KEY, analysis_id TEXT, task TEXT, corrected_label TEXT,
                                   note TEXT, created_at TEXT);""")
        con.execute("INSERT INTO analyses VALUES ('a1','stolen fraud identity scam','review','p','2026-12-01','v','{}')")
        con.execute("INSERT INTO feedback VALUES ('fb-1','a1','aspect','fraud_security','reviewed','2026-12-02')")
        con.execute("INSERT INTO feedback VALUES ('fb-2','a1','sentiment','negative',NULL,'2026-12-02')")
        con.commit()
        con.close()
        out = self.root / "regression.jsonl"
        self.assertEqual(gate.build_regression(db, out)["items"], 1)
        item = json.loads(out.read_text())
        self.assertEqual((item["gold_label"], item["source"], item["adjudicated_at"]), ("fraud_security", "review_queue", "2026-12-02"))
        report = self.run_gate(self.damaged, regression=out)
        self.assertEqual(report["regression"]["losses"], ["fb-1"])


class CommittedSplitTests(unittest.TestCase):
    def test_committed_test_file_matches_the_frozen_record(self):
        record = baseline_check.load_record(ROOT / "gate/baseline_split.json")
        path = ROOT / record["committed_test_path"]
        self.assertEqual(baseline_check.sha256(path), record["file_sha256"]["test"])
        rows = gate.read_jsonl(path)
        self.assertEqual(len(rows), record["split_sizes"]["test"])
        self.assertEqual(baseline_check.ids_digest([r["id"] for r in rows]), record["test_ids_sha256"])


if __name__ == "__main__":
    unittest.main()
