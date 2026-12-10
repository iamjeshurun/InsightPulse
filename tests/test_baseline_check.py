import json
import tempfile
import unittest
from pathlib import Path

from insightpulse_monitoring import baseline_check as bc


def write_split(root: Path, sizes: dict[str, int]) -> None:
    for name, n in sizes.items():
        rows = [{"id": f"{name}-{i}", "text": f"t{i}", "aspect": "payments"} for i in range(n)]
        (root / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


class BaselineCheckTests(unittest.TestCase):
    def test_band_is_inclusive(self):
        self.assertTrue(bc.within_band(0.639))
        self.assertTrue(bc.within_band(0.648))
        self.assertFalse(bc.within_band(0.6389))
        self.assertFalse(bc.within_band(0.6481))

    def test_identity_records_sizes_hashes_and_id_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_split(root, {"train": 3, "validation": 2, "test": 2})
            identity = bc.split_identity(root)
            self.assertEqual(identity["split_sizes"], {"train": 3, "validation": 2, "test": 2})
            self.assertEqual(set(identity["file_sha256"]), {"train", "validation", "test"})
            self.assertFalse(identity["matches_original_sizes"])
            self.assertEqual(len(identity["test_ids_sha256"]), 64)

    def test_original_run_requires_recorded_sizes_and_exact_score(self):
        rebuild = {"matches_original_sizes": False}
        original = {"matches_original_sizes": True}
        exact = bc.ORIGINAL_RUN["macro_f1"]
        self.assertFalse(bc.classify(rebuild, exact, 0.644)["original_843_run_reproduced"])
        self.assertTrue(bc.classify(original, exact, 0.644)["original_843_run_reproduced"])
        self.assertFalse(bc.classify(original, 0.6416, 0.644)["original_843_run_reproduced"])
        self.assertEqual(bc.classify(rebuild, 0.6416, 0.644)["split_label"], "later rebuild; original split not identified")

    def test_fails_when_either_measurement_leaves_band(self):
        verdict = bc.classify({"matches_original_sizes": False}, 0.6416, 0.630)
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["checks"], {"committed_in_band": True, "retrained_in_band": False})

    def test_missing_split_exits_with_status_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit) as raised:
                bc.main(["--data-dir", tmp, "--reports", tmp])
            self.assertEqual(raised.exception.code, 3)


if __name__ == "__main__":
    unittest.main()
