import unittest

from insightpulse_monitoring import trap


class TrapHelpersTests(unittest.TestCase):
    def test_class_weights_scale_only_costly_classes(self):
        rows = [{"aspect": "fraud_security"}] * 2 + [{"aspect": "payments"}] * 6
        w = trap.class_weights(rows, 0.5)
        self.assertAlmostEqual(w["fraud_security"], 8 / (2 * 2) * 0.5)
        self.assertAlmostEqual(w["payments"], 8 / (2 * 6))

    def test_bad_auto_counts_confident_errors_only(self):
        self.assertEqual(trap.bad_auto(["a", "a", "a"], ["b", "b", "a"], [0.9, 0.2, 0.9]), [1, 0, 0])

    def test_wilson_and_paired_bootstrap(self):
        lo, hi = trap.wilson(86, 843)
        self.assertLess(lo, 86 / 843)
        self.assertGreater(hi, 86 / 843)
        same = trap.paired_bootstrap([1.0, 0.0] * 50, [1.0, 0.0] * 50)
        self.assertEqual((same["estimate"], same["lo"], same["hi"]), (0.0, 0.0, 0.0))
        worse = trap.paired_bootstrap([0.0] * 100, [1.0] * 10 + [0.0] * 90)
        self.assertAlmostEqual(worse["estimate"], 0.1)
        self.assertGreater(worse["lo"], 0.0)


if __name__ == "__main__":
    unittest.main()
