import unittest

from works_radar.reconcile import reconcile


class ReconcileTest(unittest.TestCase):
    def test_same_count_different_ids_is_mismatch(self):
        r = reconcile(["a", "b", "c"], ["a", "b", "d"], 3, end_proof=True, reference=["a", "b", "c"])
        self.assertEqual((r["unique"], r["duplicates"], r["gap"]), (3, 0, 0))
        self.assertEqual(r["added"], ["d"])
        self.assertEqual(r["absent"], ["c"])
        self.assertEqual((r["missing"], r["extra"]), (["c"], ["d"]))
        self.assertEqual(r["status"], "mismatch")

    def test_previous_does_not_decide_full_collection(self):
        r = reconcile(["old"], ["x", "y"], 2, end_proof=True)
        self.assertEqual((r["added"], r["absent"]), (["x", "y"], ["old"]))
        self.assertEqual(r["status"], "traversed")
        self.assertIsNone(r["missing"])
        self.assertIsNone(r["extra"])

    def test_verified_and_status_precedence(self):
        r = reconcile([], ["x"], 1, end_proof=True, reference=["x"])
        self.assertEqual(r["status"], "verified")
        r = reconcile([], ["x"], 1, end_proof=False, reference=["x"])
        self.assertEqual(r["status"], "incomplete")
        r = reconcile([], ["x"], 1, end_proof=True, interrupted=True)
        self.assertEqual(r["status"], "incomplete")
        r = reconcile([], ["x"], 2, end_proof=True, reference=["x"])
        self.assertEqual((r["gap"], r["status"]), (1, "mismatch"))

    def test_duplicates_and_strict_values(self):
        r = reconcile([], ["a", "a", "b"], None, end_proof=True)
        self.assertEqual((r["unique"], r["duplicates"], r["gap"]), (2, 1, None))
        self.assertEqual(r["status"], "traversed")
        for bad in (["a", ""], ["a", "   "], ["a", 1]):
            with self.assertRaises(ValueError):
                reconcile([], bad, 1, end_proof=True)
        for bad in (True, -1, 1.0, "1"):
            with self.assertRaises(ValueError):
                reconcile([], ["a"], bad, end_proof=True)
        with self.assertRaises(ValueError):
            reconcile([], "ab", 1, end_proof=True)
