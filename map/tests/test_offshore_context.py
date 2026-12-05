"""Water metadata never establishes eligibility or enables an offshore model."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools/clustering'))
from build_offshore_context import annotate


class OffshoreContext(unittest.TestCase):
    def test_water_is_retained_without_feasibility_or_fabricated_measurements(self):
        source = {'cell_id': 'water', 'water_fraction': 1., 'waterbody_names': 'Lake Ontario'}
        row = annotate(source)
        self.assertEqual(row['waterbody_names'], 'Lake Ontario')
        self.assertEqual(row['water_context'], 'mapped_water_retained_for_future_review')
        self.assertEqual(row['offshore_wind_assessment'], 'not_assessed')
        self.assertFalse(row['offshore_scenario_enabled'])
        self.assertIsNone(row['water_depth_m'])
        self.assertIsNone(row['distance_to_shore_m'])
        self.assertEqual(source, {'cell_id': 'water', 'water_fraction': 1., 'waterbody_names': 'Lake Ontario'})

    def test_absent_measurement_is_unknown_not_land(self):
        self.assertEqual(annotate({'cell_id': 'unknown'})['water_context'], 'water_overlap_unknown')

    def test_named_touch_without_water_area_does_not_invent_water(self):
        row = annotate({'cell_id': 'shore', 'water_fraction': 0., 'waterbody_names': 'Lake Huron'})
        self.assertEqual(row['water_context'], 'no_mapped_water_overlap')
        self.assertEqual(row['offshore_wind_assessment'], 'not_assessed')

    def test_partial_cell_retains_fraction_instead_of_global_verdict(self):
        row = annotate({'cell_id': 'mixed', 'water_fraction': .2})
        self.assertEqual(row['water_fraction'], .2)
        self.assertNotIn('feasible', row)

    def test_invalid_fraction_rejected(self):
        for value in [-1, 2, float('nan')]:
            with self.assertRaises(ValueError):
                annotate({'cell_id': 'bad', 'water_fraction': value})


if __name__ == '__main__':
    unittest.main()
