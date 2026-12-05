"""A new region has its own grid/manifests and cannot silently inherit WD rows."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools/clustering'))
import build_location_table as location
import build_screened_table as screened
from run_screened_prototype import build_steps


class RegionalStudyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(prefix='rez-regional-study-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.addCleanup(patch.stopall)
        patch.object(location,'ROOT',self.root).start()
        patch.object(screened,'ROOT',self.root).start()
        patch.object(location,'check_map_unchanged',lambda:{'unchanged':True}).start()
        patch.object(screened,'check_map_unchanged',lambda:{'unchanged':True}).start()
        self.config={'schema_version':1,'study_id':'huntsville-100km2','name':'Huntsville',
            'node_prefix':'HV','crs':'EPSG:26917','cell_size_m':1000,'sample_m':20,
            'bounds':[634123.456,5015123.456,644123.456,5025123.456],
            'raster_manifest':'rasters.json','vector_manifest':'vectors.json','preparation_manifest':'prepared.json'}
        for key in ['raster_manifest','vector_manifest','preparation_manifest']:
            (self.root/self.config[key]).write_text(json.dumps({'layers':{}}))
        self.path=self.root/'study.json'
        self.path.write_text(json.dumps(self.config))
        (self.root/'screen').mkdir()
        (self.root/'screen/run.json').write_text(json.dumps({'run_id':'huntsville-screen','public_sources_only':True,'files':{}}))

    def test_exact_centered_bounds_not_snapped_to_old_grid(self):
        builder=location.TableBuilder(self.root/'output',study_config=self.path)
        self.assertEqual(builder.bounds,self.config['bounds'])
        self.assertEqual((builder.width,builder.height),(10,10))
        self.assertEqual(builder.node_prefix,'HV')
        self.assertAlmostEqual(sum(g.area for g in builder.cells)/1e6,100)
        self.assertEqual(builder.manifest_paths['raster_manifest'],'rasters.json')

    def test_explicit_study_does_not_read_a_wd_baseline(self):
        builder=screened.ScreenedBuilder(self.root/'output',self.root/'does-not-exist',
                                         screening_run=self.root/'screen',study_config=self.path)
        self.assertIsNone(builder.baseline)
        self.assertEqual(builder.meta['cell_count'],100)
        self.assertNotIn('location_table.json',' '.join(builder.base.records))
        self.assertIn('study.json',builder.base.records)

    def test_explicit_study_cannot_silently_use_current_screen(self):
        with self.assertRaisesRegex(ValueError,'explicit screening'):
            screened.ScreenedBuilder(self.root/'output',self.root/'unused',study_config=self.path)

    def test_invalid_grid_is_rejected(self):
        for change in [{'sample_m':30},{'crs':'EPSG:4326'}, {'bounds':[0,0,10500,10000]}]:
            self.path.write_text(json.dumps(dict(self.config,**change)))
            with self.assertRaises(ValueError):location.study_configuration(self.path)

    def test_fragment_ids_use_local_prefix(self):
        status=np.ones((50,50),dtype='uint8');status[2:5,2:5]=3
        _,rows,parents=screened.fragment_labels(status,1,1,node_prefix='HV')
        self.assertEqual(rows[0]['node_id'],'HV-R000-C000-F001')
        self.assertEqual(parents[0]['cell_id'],'HV-R000-C000')

    def test_regional_runner_omits_wd_only_offshore_companion(self):
        steps=build_steps(Path('/new-run'),Path('/new-screen'),self.path)
        self.assertEqual(steps[0][1][-2:],['--study-config',str(self.path)])
        self.assertNotIn('build_offshore_context.py',[script for script,_ in steps])
        self.assertIn('build_offshore_context.py',[script for script,_ in build_steps(Path('/legacy'))])


if __name__=='__main__':unittest.main()
