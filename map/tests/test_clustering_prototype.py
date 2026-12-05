"""Scientific contracts for the clustering prototype, using small synthetic grids."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/clustering"))
from cluster_locations import (canonical_labels, cluster_components, fit_labels,
                               grid_adjacency, prepare_features, adjusted_rand_score, np)


def example_table(size=5):
    rows = [{"cell_id": f"r{r:02d}c{c:02d}", "row": r, "col": c, "area_km2": 1.0,
             "wind": 5 + r * .3 + c * .01, "solar": 3 + c * .2,
             "water": 1.0 if c == 2 else 0.0, "soil": str((r + c) % 3 + 1),
             "unwilling": bool(r < 2), "missing": None, "constant": 7.0}
            for r in range(size) for c in range(size)]
    return {"rows": rows, "columns": {"wind": {"type": "numeric"}, "solar": {"type": "numeric"},
                                       "water": {"type": "numeric"}, "soil": {"type": "categorical"},
                                       "unwilling": {"type": "categorical"}, "missing": {"type": "numeric"},
                                       "constant": {"type": "numeric"}},
            "feature_groups": {"resources": ["wind", "solar"], "land": ["water", "soil"],
                               "municipal": ["unwilling"], "unused": ["missing", "constant"]}}


class ClusteringContracts(unittest.TestCase):
    def test_rook_graph_has_only_shared_edges_and_retains_water(self):
        table = example_table(3)
        graph = grid_adjacency(table["rows"])
        self.assertEqual(graph.shape, (9, 9))
        self.assertEqual(graph[0, 1], 1)
        self.assertEqual(graph[0, 3], 1)
        self.assertEqual(graph[0, 4], 0)
        self.assertEqual(graph[1, 2], 1)  # water cell retained
        self.assertEqual(graph.nnz, 24)

    def test_gap_is_rejected_not_bridged(self):
        rows = example_table(3)["rows"]
        rows = [row for row in rows if row["col"] != 1]
        with self.assertRaisesRegex(ValueError, "disconnected"):
            grid_adjacency(rows)

    def test_duplicate_cells_rejected(self):
        rows = example_table(3)["rows"]
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            grid_adjacency(rows + [rows[0]])

    def test_numeric_unit_changes_do_not_change_similarity(self):
        table = example_table()
        original, _ = prepare_features(table)
        for row in table["rows"]:
            row["wind"] = row["wind"] * 1000 + 42
        transformed, _ = prepare_features(table)
        np.testing.assert_allclose(original, transformed, atol=1e-12)

    def test_equal_family_variance_and_no_numeric_soil_order(self):
        table = example_table()
        matrix, info = prepare_features(table)
        self.assertEqual(matrix.shape[0], len(table["rows"]))
        for family in info["families"].values():
            if family["status"] == "retained":
                self.assertAlmostEqual(family["balanced_total_variance"], 1.0)
        self.assertEqual(info["families"]["unused"]["status"], "dropped_no_variable_evidence")
        self.assertTrue(any(name.startswith('soil=') for name in info["feature_names"]))
        self.assertNotIn("soil", info["feature_names"])

    def test_partial_missing_is_distinguishable_and_not_written_to_raw(self):
        table = example_table()
        table["rows"][0]["wind"] = None
        matrix, info = prepare_features(table)
        self.assertIsNone(table["rows"][0]["wind"])
        self.assertTrue(np.isfinite(matrix).all())
        self.assertIn("wind__missing", info["feature_names"])
        self.assertEqual(info["families"]["resources"]["columns"]["wind"]["missing_count"], 1)

    def test_all_missing_is_never_converted_to_observed_zero(self):
        table = {"rows": [{"cell_id": "a", "x": None}, {"cell_id": "b", "x": None}],
                 "columns": {"x": {"type": "numeric"}}, "feature_groups": {"only": ["x"]}}
        with self.assertRaisesRegex(ValueError, "No variable observed"):
            prepare_features(table)
        self.assertIsNone(table["rows"][0]["x"])

    def test_same_column_cannot_be_counted_twice(self):
        table = example_table()
        table["feature_groups"]["duplicate"] = ["wind"]
        with self.assertRaisesRegex(ValueError, "repeated"):
            prepare_features(table)

    def test_ward_connected_and_seeded_kmeans_reproducible(self):
        table = example_table()
        matrix, _ = prepare_features(table)
        graph = grid_adjacency(table["rows"])
        ward = fit_labels(matrix, graph, table["rows"], "ward", 4)
        self.assertTrue(all(n == 1 for n in cluster_components(ward, graph).values()))
        first = fit_labels(matrix, graph, table["rows"], "kmeans", 4, seed=17)
        second = fit_labels(matrix, graph, table["rows"], "kmeans", 4, seed=17)
        np.testing.assert_array_equal(first, second)
        self.assertEqual(len(ward), len(table["rows"]))

    def test_label_names_do_not_change_partition_comparison(self):
        rows = example_table(2)["rows"]
        a = np.array([0, 0, 1, 1])
        b = np.array([8, 8, 5, 5])
        self.assertEqual(adjusted_rand_score(a, b), 1.0)
        np.testing.assert_array_equal(canonical_labels(a, rows), canonical_labels(b, rows))

    def test_resource_sensitivity_removes_only_requested_family(self):
        table = example_table()
        matrix, info = prepare_features(table, omitted_families=("resources",))
        self.assertEqual(matrix.shape[0], len(table["rows"]))
        self.assertEqual(info["families"]["resources"]["status"], "omitted_for_sensitivity")
        self.assertFalse(set(info["feature_names"]) & {"wind", "solar"})
        self.assertTrue(any(name.startswith('unwilling=') for name in info["feature_names"]))


if __name__ == "__main__":
    unittest.main()
