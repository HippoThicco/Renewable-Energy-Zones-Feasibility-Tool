"""User-facing acceptance cases for the separate footprint comparison."""
from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools/screening'))
from run_reviewed_pilot import screening_overrides
from reviewed_rules import classify_reviewed, EXCLUSION_BITS


class FootprintScenarioTests(unittest.TestCase):
    def test_default_rules_keep_original_safeguard_and_nonblocking_footprints(self):
        options=screening_overrides({})
        self.assertEqual(options['airport_buffer_m'],10000)
        self.assertFalse(options['exclude_building_footprints'])
        self.assertFalse(options['exclude_all_physical_roads'])

    def test_explicit_new_scenario_does_not_create_a_small_area_filter(self):
        options=screening_overrides({'screening_overrides':{'airport_buffer_m':0,
            'exclude_building_footprints':True,'exclude_all_physical_roads':True}})
        self.assertEqual(options['minimum_fragment_area_m2'],0)
        self.assertEqual(options['road_representation'],'20m_centreline_touched_cells')

    def test_unreviewed_width_buffer_or_minimum_area_cannot_enter_silently(self):
        for change in ({'airport_buffer_m':5000},{'road_representation':'assume_10m_width'},
                       {'minimum_fragment_area_m2':1000},{'exclude_all_physical_roads':'true'}):
            with self.assertRaises(ValueError):screening_overrides({'screening_overrides':change})

    def test_only_recorded_footprint_cells_block_both_technologies(self):
        domain=np.ones((5,5),bool);building=np.zeros_like(domain);roads=np.zeros_like(domain)
        airport=np.zeros_like(domain);water=np.zeros_like(domain)
        building[2,2]=True;roads[:,0]=True;airport[0,4]=True;water[4,4]=True
        for tech in ('wind','solar'):
            output=classify_reviewed(tech,domain,{
                'building_footprint':building,'mapped_road_cell':roads,'airport_footprint':airport,
                'water':water,'airport_buffer_10km':np.zeros_like(domain),
                'unresolved_geometry':roads.copy()}, {'aviation_review':domain,'soil_missing':domain})
            expected=building|roads|airport|water
            np.testing.assert_array_equal(output['status']==1,expected)
            np.testing.assert_array_equal(output['status']==3,~expected)
            self.assertEqual(int(output['status'][2,3]),3,'Neighbouring land is not given a house setback')
            self.assertEqual(int(output['status'][1,4]),3,'Neighbouring land is not given an airport buffer')
            self.assertTrue(int(output['exclusion_bits'][2,2]) & (1<<EXCLUSION_BITS['building_footprint']))
            self.assertEqual(int(output['status'][2,0]),1,'Road exclusion wins over its unresolved-width flag')


if __name__=='__main__':unittest.main()
