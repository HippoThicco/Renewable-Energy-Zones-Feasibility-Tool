"""Regional grid contracts and native-cell evidence, independent of source downloads."""
import copy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.transform import from_origin

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools/screening'))
import run_reviewed_pilot as production
import verify_reviewed_pilot as independent

HUNTSVILLE_BOUNDS = [634678.1519879013,5015789.110317766,644678.1519879013,5025789.110317766]


class RegionalReviewedGridTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(prefix='rez-reviewed-region-tests-')
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.data=self.root/'data/screening'
        self.data.mkdir(parents=True)
        self.addCleanup(patch.stopall)
        for module in (production,independent):
            patch.object(module,'ROOT',self.root).start()
            patch.object(module,'DATA',self.data).start()
            patch.object(module,'owned',lambda value:(self.root/value).resolve()).start()
            patch.object(module,'relative',lambda value:str(Path(value).resolve().relative_to(self.root))).start()
            patch.object(module,'check_map_unchanged',lambda:{'unchanged':True,'file_count':0}).start()
        for name in ['manifests/additional_sources.json','manifests/vectors.json','manifests/rasters.json',
                     'prepared/wellington_dufferin/preparation.json']:
            path=self.data/name;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(json.dumps({'layers':{}}))
        for name in ['prepared.json','vectors.json','rasters.json']:
            (self.root/name).write_text(json.dumps({'layers':{}}))
        self.config={'schema_version':1,'study_id':'huntsville-100km2','name':'Huntsville · 100 km²',
            'node_prefix':'HV','crs':'EPSG:26917','cell_size_m':1000,'sample_m':20,
            'bounds':HUNTSVILLE_BOUNDS,'preparation_manifest':'prepared.json',
            'vector_manifest':'vectors.json','raster_manifest':'rasters.json','infrastructure':'infra'}
        self.config_path=self.root/'study.json'
        self.config_path.write_text(json.dumps(self.config))

    def builder(self,change=None,name='screen'):
        if change is not None:self.config_path.write_text(json.dumps(dict(self.config,**change)))
        return production.ReviewedPilot(self.root/name,study_config=self.config_path)

    def verifier(self,change=None):
        config=copy.deepcopy(self.config)
        if change:config.update(change)
        self.config_path.write_text(json.dumps(config))
        run=self.root/'review';run.mkdir()
        bounds=config['bounds'];size=config['sample_m']
        record={'run_id':'test','public_sources_only':True,'mode':'reviewed_location_screen_no_scores',
            'study_config':'study.json','files':{},'grid':{'height':round((bounds[3]-bounds[1])/size),
            'width':round((bounds[2]-bounds[0])/size),'crs':config['crs'],
            'transform':list(from_origin(bounds[0],bounds[3],size,size))[:6]}}
        (run/'run.json').write_text(json.dumps(record))
        (run/'Study Config.json').write_text(json.dumps(config))
        (run/'Reason Catalog.json').write_bytes((PROJECT/'outputs/screening/2026-11-27-wellington-dufferin-reviewed-02/Reason Catalog.json').read_bytes())
        return independent.IndependentReview(run,self.root/'unused-old')

    def test_huntsville_extent_is_100km2_without_inward_snapping(self):
        builder=self.builder()
        self.assertEqual(builder.shape,(500,500))
        self.assertEqual(builder.bounds,tuple(HUNTSVILLE_BOUNDS))
        self.assertEqual(builder.domain.area,100_000_000)
        self.assertAlmostEqual(np.prod(builder.shape)*builder.resolution**2/1e6,100)
        self.assertEqual(builder.transform*(0,0),(HUNTSVILLE_BOUNDS[0],HUNTSVILLE_BOUNDS[3]))
        checker=self.verifier()
        self.assertEqual(checker.grid,(builder.shape,builder.transform,builder.crs))

    def test_legacy_default_stays_the_original_wd_rectangle(self):
        builder=production.ReviewedPilot(self.root/'legacy')
        self.assertEqual(builder.shape,(3300,3000))
        self.assertEqual(builder.bounds,(520000,4839000,580000,4905000))
        self.assertEqual(builder.domain.area/1e6,3960)
        self.assertIsNone(builder.study_path)

    def test_unknown_sampling_interval_is_not_silently_rescaled(self):
        with self.assertRaisesRegex(ValueError,'20 m'):
            self.builder({'sample_m':30})
        self.assertFalse((self.root/'screen').exists())
        with self.assertRaises(ValueError):self.verifier({'sample_m':30})

    def test_partial_pixel_extent_is_rejected_before_creating_output(self):
        bounds=HUNTSVILLE_BOUNDS.copy();bounds[2]+=.02
        with self.assertRaisesRegex(ValueError,'integral'):
            self.builder({'bounds':bounds})
        self.assertFalse((self.root/'screen').exists())

    def test_explicit_empty_study_cannot_fall_back_to_wd(self):
        self.config_path.write_text('{}')
        with self.assertRaises(ValueError):
            production.ReviewedPilot(self.root/'screen',study_config=self.config_path)
        self.assertFalse((self.root/'screen').exists())

    def test_native_lookup_preserves_the_30m_observation_and_nodata(self):
        # An intentionally offset 30 m source gives a known repeating pattern
        # on the 20 m analysis lattice. A warp, rounding or reused WD origin fails.
        x0,_,_,y1=HUNTSVILLE_BOUNDS
        rr,cc=np.indices((334,334));source=(rr*1000+cc).astype('float32')
        source[100,100]=-9999
        path=self.root/'native.tif'
        with rasterio.open(path,'w',driver='GTiff',height=334,width=334,count=1,dtype='float32',
                           crs='EPSG:26917',transform=from_origin(x0-5,y1+5,30,30),nodata=-9999) as dst:
            dst.write(source,1)
        actual=production.native_samples(path,bounds=HUNTSVILLE_BOUNDS,shape=(500,500))
        checked=independent.exact_native_grid(path,((500,500),from_origin(x0,y1,20,20),'EPSG:26917'))
        np.testing.assert_equal(actual,checked)
        np.testing.assert_array_equal(actual[0,:8],[0,1,1,2,3,3,4,5])
        np.testing.assert_array_equal(actual[:8,0],[0,1000,1000,2000,3000,3000,4000,5000])
        self.assertEqual(actual[-1,-1],333333)
        self.assertTrue(np.isnan(actual[150,150]))
        self.assertEqual(actual.shape,(500,500))
        # A complete footprint cannot be claimed when even one edge is absent.
        with self.assertRaisesRegex(ValueError,'cover the pilot'):
            production.native_samples(path,bounds=[x0-40,0,0,y1],shape=(1,1))

    def test_empty_but_successfully_queried_soil_does_not_invent_a_rating(self):
        columns={f'{prefix}{i}':pd.Series(dtype='object') for prefix in ['CLI','PERCENT'] for i in (1,2,3)}
        soil=gpd.GeoDataFrame(columns,geometry=gpd.GeoSeries([],crs='EPSG:26917'),crs='EPSG:26917')
        builder=self.builder()
        predicates=production.soil_predicates(soil)
        audit=independent.soil_membership(soil)
        self.assertEqual(predicates['excluded'].size,0)
        self.assertEqual(audit['excluded'].size,0)
        mask=builder.burn('soil_classes_1_3',soil,save=False)
        self.assertEqual(mask.shape,(500,500))
        self.assertFalse(mask.any())
        self.assertFalse((builder.output/'Screening Evidence.gpkg').exists())
        self.assertEqual(builder.evidence['soil_classes_1_3']['components'][0]['features'],0)


if __name__=='__main__':unittest.main()
