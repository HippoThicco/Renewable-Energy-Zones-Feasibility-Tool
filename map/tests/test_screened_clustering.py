"""Scientific contracts for screened, area-weighted two-stage clustering."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/clustering'))
from cluster_screened import (np, graph_from_raster, weighted_features, weighted_ward,
                              feature_partition, geographic_partition, connected_components)


class ScreenedClusteringContracts(unittest.TestCase):
    def test_graph_does_not_bridge_excluded_or_diagonal_pixels(self):
        labels = np.array([[1, 0, 2], [0, 3, 2], [4, 3, 0]])
        g = graph_from_raster(labels, 4)
        self.assertEqual(g[0].nnz, 0)
        self.assertEqual(g[2, 1], 1)
        self.assertEqual(g[3, 2], 1)
        self.assertEqual(connected_components(g, directed=False, return_labels=False), 2)

    def test_ward_rejects_disconnected_input(self):
        g = graph_from_raster(np.array([[1, 0, 2]]), 2)
        with self.assertRaisesRegex(ValueError, 'never bridge'):
            weighted_ward(np.array([[1.], [2.]]), np.ones(2), g, 1)

    def test_ward_cost_is_area_weighted_increase_in_sse(self):
        g = graph_from_raster(np.array([[1, 2]]), 2)
        x, w = np.array([[2., 5.], [8., 7.]]), np.array([.2, .8])
        labels, history = weighted_ward(x, w, g, 1)
        centre = np.average(x, axis=0, weights=w)
        expected = float(np.sum(w[:, None]*(x-centre)**2))
        self.assertAlmostEqual(history[0]['delta_sse'], expected)
        self.assertEqual(labels.tolist(), [1, 1])

    def test_disjoint_components_and_geographic_boundaries_remain_separate(self):
        g = graph_from_raster(np.array([[1, 2, 3, 4, 0, 5, 6]]), 6)
        geographic = np.array([1, 1, 2, 2, 1, 1])
        labels, _ = feature_partition(np.arange(6.)[:, None], np.ones(6), g, geographic)
        self.assertEqual(len(set(labels)), 3)
        for k in np.unique(labels):
            ix = np.flatnonzero(labels == k)
            self.assertEqual(len(np.unique(geographic[ix])), 1)
            self.assertEqual(connected_components(g[ix][:, ix], directed=False, return_labels=False), 1)

    def test_feature_split_joins_similar_adjacent_locations(self):
        g = graph_from_raster(np.array([[1, 2, 3, 4]]), 4)
        labels, _ = weighted_ward(np.array([[0.], [.1], [10.], [10.2]]), np.ones(4), g, 2)
        self.assertEqual(labels.tolist(), [1, 1, 2, 2])

    def test_scaling_uses_candidate_area_and_preserves_missingness(self):
        table = {'rows': [{'v': 0., 'soil': 'UNKNOWN'}, {'v': 10., 'soil': '3'}, {'v': None, 'soil': '3'}],
                 'columns': {'v': {'type': 'numeric'}, 'soil': {'type': 'categorical'}},
                 'feature_groups': {'land': ['v', 'soil']}}
        weights = np.array([1., 3., 2.])
        x, prep = weighted_features(table, weights)
        self.assertIsNone(table['rows'][2]['v'])
        rec = prep['families']['land']['columns']['v']
        self.assertEqual(rec['imputation_median'], 10.)
        self.assertAlmostEqual(rec['mean'], 50/6)
        self.assertIn('v__missing', prep['feature_names'])
        self.assertAlmostEqual(float(np.average(x*x, axis=0, weights=weights).sum()), 1.)

    def test_coordinate_groups_ignore_other_features_and_are_reproducible(self):
        rows = [{'easting_m': float(i*1000), 'northing_m': float((i%3)*200), 'wind': i} for i in range(12)]
        weights = np.arange(1., 13.)
        a = geographic_partition(rows, weights, 3)
        for r in rows:
            r['wind'] *= 99999
            r['easting_m'] += 500000
        b = geographic_partition(rows, weights, 3)
        np.testing.assert_array_equal(a, b)


if __name__ == '__main__':
    unittest.main()
