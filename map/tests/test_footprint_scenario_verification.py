"""Independent verifier contracts for airport, building and physical-road choices."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

import geopandas as gpd
import numpy as np
from rasterio.transform import from_origin
from shapely.geometry import LineString, box

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools/screening'))
from verify_reviewed_pilot import (BOTH, EXCLUSIONS, FOOTPRINT_EXCLUSIONS, REVIEWS,
    IndependentReview, physical_road_rows, scenario_settings, states_from_bits, verify_catalog)


def reason_catalog(extended=False):
    exclusions = dict(EXCLUSIONS)
    if extended:exclusions.update(FOOTPRINT_EXCLUSIONS)
    catalog = {}
    for channel, keys in [('exclusion',exclusions),('review',REVIEWS)]:
        for bit,key in enumerate(keys):
            catalog[key] = {'bit':bit,'bitmask':str(1<<bit),'channel':channel,
                'state':'excluded' if channel=='exclusion' else 'unresolved' if key=='unresolved_geometry' else 'review',
                'technologies':list(exclusions[key] if channel=='exclusion' else BOTH)}
    return catalog


class FootprintVerificationContracts(unittest.TestCase):
    def test_legacy_and_extended_catalogs_are_both_accepted(self):
        legacy = reason_catalog(); verify_catalog(legacy)
        extended = reason_catalog(True); verify_catalog(extended)
        for key in legacy:self.assertEqual(legacy[key],extended[key])
        del extended['building_footprint']
        with self.assertRaises(ValueError):verify_catalog(extended)

    def test_new_footprint_reasons_apply_to_both_technologies(self):
        catalog = reason_catalog(True)
        catalog['mapped_road_cell']['technologies']=['wind']
        with self.assertRaises(ValueError):verify_catalog(catalog)

    def test_scenario_defaults_preserve_older_rules_and_require_recorded_new_bits(self):
        legacy = reason_catalog()
        self.assertEqual(scenario_settings({},legacy)['airport_buffer_m'],10000)
        scenario={'screening_overrides':{'airport_buffer_m':0,'exclude_building_footprints':True,
                  'exclude_all_physical_roads':True,'road_representation':'20m_centreline_touched_cells',
                  'minimum_fragment_area_m2':0}}
        with self.assertRaises(ValueError):scenario_settings(scenario,legacy)
        values=scenario_settings(scenario,reason_catalog(True))
        self.assertEqual(values['airport_buffer_m'],0)
        self.assertTrue(values['exclude_building_footprints'])
        self.assertEqual(values['minimum_fragment_area_m2'],0)
        for name,value in [('airport_buffer_m',500),('minimum_fragment_area_m2',400),
                           ('exclude_all_physical_roads','true'),('road_representation','guessed_road_width')]:
            changed=deepcopy(scenario);changed['screening_overrides'][name]=value
            with self.subTest(name=name),self.assertRaises(ValueError):
                scenario_settings(changed,reason_catalog(True))

    def test_physical_road_filter_does_not_admit_ferries_virtual_links_or_unknowns(self):
        frame=gpd.GeoDataFrame({'ROAD_ELEMENT_TYPE':['ROAD ELEMENT','FERRY CONNECTION','VIRTUAL CONNECTION',None],
                                'OGF_ID':[1,2,3,4]},geometry=[LineString([(0,i),(1,i)]) for i in range(4)],crs=26917)
        self.assertEqual(physical_road_rows(frame).OGF_ID.tolist(),[1])
        with self.assertRaises(ValueError):physical_road_rows(frame.drop(columns='ROAD_ELEMENT_TYPE'))

    def test_building_polygon_and_road_crossing_have_no_added_setback(self):
        verifier=IndependentReview.__new__(IndependentReview)
        verifier.shape=(5,5);verifier.transform=from_origin(0,100,20,20)
        verifier.catalog=reason_catalog(True)
        verifier.scenario=scenario_settings({'screening_overrides':{
            'airport_buffer_m':0,'exclude_building_footprints':True,
            'exclude_all_physical_roads':True}},verifier.catalog)
        sources={
            'buildings':gpd.GeoDataFrame(geometry=[box(5,65,10,70)],crs=26917),
            'roads':gpd.GeoDataFrame({'ROAD_ELEMENT_TYPE':['ROAD ELEMENT','FERRY CONNECTION']},
                geometry=[LineString([(50,0),(50,100)]),LineString([(90,0),(90,100)])],crs=26917)}
        verifier.source=lambda key:sources[key]
        verifier.sources={'buildings':{},'roads':{}}
        masks={};verifier.check=lambda key,mask:masks.__setitem__(key,mask)
        verifier.footprint_rules()
        building=np.zeros((5,5),bool);building[1,0]=True
        road=np.zeros((5,5),bool);road[:,2]=True
        np.testing.assert_array_equal(masks['building_footprint'],building)
        np.testing.assert_array_equal(masks['mapped_road_cell'],road)
        # A neighbouring empty grid cell is not excluded by a building setback.
        exclusions=(building|road).astype('uint64')
        reviews=np.ones((5,5),dtype='uint64')
        status=states_from_bits(exclusions,reviews,4)
        self.assertEqual(status[1,1],3)
        self.assertTrue((status[building|road]==1).all())


if __name__=='__main__':unittest.main()
