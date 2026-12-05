"""Filtering contracts: excluded/unknown land never affects candidate means."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/clustering"))
from build_screened_table import fragment_labels, masked_means, np


class ScreenedTableContracts(unittest.TestCase):
    def test_partial_parent_keeps_only_potential_and_splits_diagonal(self):
        status = np.full((50, 50), 2, dtype="uint8")
        status[0, 0:2] = 3
        status[1, 2] = 3  # diagonal touch does not join
        status[4, 4] = 1
        labels, rows, parents = fragment_labels(status, 1, 1)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["pixel_count"], 2)
        self.assertEqual(rows[1]["pixel_count"], 1)
        self.assertEqual(rows[0]["parent_cell_id"], "WD-R000-C000")
        self.assertEqual(rows[0]["area_km2"], .0008)
        np.testing.assert_array_equal(labels > 0, status == 3)
        self.assertAlmostEqual(sum(parents[0][k + "_fraction"] for k in ["excluded", "uncertain", "potential"]), 1)

    def test_fragments_never_cross_parent_boundaries(self):
        status = np.full((50, 100), 1, dtype="uint8")
        status[20, 49:51] = 3
        labels, rows, parents = fragment_labels(status, 1, 2)
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(labels[20, 49], labels[20, 50])
        self.assertNotEqual(rows[0]["parent_cell_id"], rows[1]["parent_cell_id"])
        self.assertEqual(sum(r["pixel_count"] for r in rows), 2)

    def test_masked_mean_is_not_the_gross_cell_mean(self):
        labels = np.array([[1, 1, 0], [0, 2, 2]], dtype="int32")
        values = np.array([[2., 4., 9999.], [np.nan, 10., 20.]])
        np.testing.assert_allclose(masked_means(values, labels, 2), [3., 15.])

    def test_missing_candidate_data_fails_instead_of_imputing_clearance(self):
        with self.assertRaisesRegex(ValueError, "missing native"):
            masked_means(np.array([[np.nan]]), np.array([[1]]), 1)

    def test_no_candidate_returns_empty_not_uncertain(self):
        status = np.full((50, 50), 2, dtype="uint8")
        labels, rows, parents = fragment_labels(status, 1, 1)
        self.assertEqual(rows, [])
        self.assertFalse(labels.any())
        self.assertEqual(parents[0]["uncertain_fraction"], 1)
        self.assertEqual(parents[0]["potential_fraction"], 0)

    def test_unrecognised_screening_status_fails(self):
        with self.assertRaisesRegex(ValueError, "unrecognised"):
            fragment_labels(np.zeros((50, 50), dtype="uint8"), 1, 1)


if __name__ == "__main__":
    unittest.main()
