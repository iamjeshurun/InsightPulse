import json
import tempfile
import unittest
from pathlib import Path

from insightpulse_monitoring import baseline_check as bc


def write_split(root: Path, sizes: dict[str, int]) -> None:
    for name, n in sizes.items():
        rows = [{"id": f"{name}-{i}", "text": f"t{i}", "aspect": "payments"} for i in range(n)]
        (root / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def record_for(identity: dict, committed: float = 0.6416, retrained: float = 0.6439) -> dict:
    return {"name": "test", "split_sizes": identity["split_sizes"], "file_sha256": identity["file_sha256"],
            "test_ids_sha256": identity["test_ids_sha256"], "model_sha256": "m",
            "committed_macro_f1": committed, "retrained_macro_f1": retrained}


class BaselineCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        write_split(self.root, {"train": 3, "validation": 2, "test": 2})
        self.identity = bc.split_identity(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_band_is_inclusive(self):
        self.assertTrue(bc.within_band(0.639))
        self.assertTrue(bc.within_band(0.648))
        self.assertFalse(bc.within_band(0.6389))
        self.assertFalse(bc.within_band(0.6481))

    def test_identity_records_sizes_hashes_and_id_digest(self):
        self.assertEqual(self.identity["split_sizes"], {"train": 3, "validation": 2, "test": 2})
        self.assertEqual(set(self.identity["file_sha256"]), {"train", "validation", "test"})
        self.assertEqual(self.identity["test_ids_sha256"], bc.ids_digest(["test-1", "test-0"]))

    def test_passes_when_split_model_and_scores_match_record(self):
        verdict = bc.classify(record_for(self.identity), self.identity, "m", 0.6416, 0.6445)
        self.assertTrue(verdict["passed"], verdict["checks"])

    def test_fails_on_a_different_split(self):
        other = dict(self.identity, test_ids_sha256="0" * 64)
        verdict = bc.classify(record_for(self.identity), other, "m", 0.6416, 0.6439)
        self.assertFalse(verdict["passed"])
        self.assertFalse(verdict["checks"]["test_ids_match"])

    def test_fails_on_a_different_model_file_or_moved_committed_score(self):
        rec = record_for(self.identity)
        self.assertFalse(bc.classify(rec, self.identity, "other", 0.6416, 0.6439)["checks"]["model_file_matches"])
        self.assertFalse(bc.classify(rec, self.identity, "m", 0.6417, 0.6439)["checks"]["committed_reproduces"])

    def test_retrain_tolerance_and_band(self):
        rec = record_for(self.identity)
        self.assertFalse(bc.classify(rec, self.identity, "m", 0.6416, 0.6439 + 0.0021)["checks"]["retrained_reproduces"])
        low = record_for(self.identity, retrained=0.6385)
        verdict = bc.classify(low, self.identity, "m", 0.6416, 0.6385)
        self.assertFalse(verdict["checks"]["retrained_in_band"])

    def test_missing_split_exits_with_status_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit) as raised:
                bc.main(["--data-dir", tmp, "--reports", tmp])
            self.assertEqual(raised.exception.code, 3)

    def test_committed_record_is_self_consistent(self):
        record = bc.load_record(Path(__file__).resolve().parents[1] / "gate/baseline_split.json")
        self.assertEqual(len(record["test_ids"]), record["split_sizes"]["test"])
        self.assertEqual(bc.ids_digest(record["test_ids"]), record["test_ids_sha256"])


if __name__ == "__main__":
    unittest.main()
