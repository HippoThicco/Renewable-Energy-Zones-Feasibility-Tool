"""A separate reviewed run can be consumed without redirecting the current map."""
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools/clustering'))
import build_screened_table as tables
from run_screened_prototype import build_steps, explanation_for


class ScreeningSourceCompatibility(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix='rez-explicit-source-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.current = Path('outputs/screening/current/run.json')
        self.reviewed = Path('outputs/screening/reviewed/run.json')
        for path in [self.current, self.reviewed]:
            (self.root/path).parent.mkdir(parents=True)
            (self.root/path).write_text(json.dumps({'run_id': path.parent.name,
                                                  'public_sources_only': True,
                                                  'files': {'wind_status.tif': 'recorded-hash'}}))
        self.pointer = self.root/'data/screening/config/current_siting_run.json'
        self.pointer.parent.mkdir(parents=True)
        self.pointer.write_text(json.dumps({'run': str(self.current)}))
        self.pointer_before = self.pointer.read_bytes()
        self.addCleanup(patch.stopall)
        patch.object(tables, 'ROOT', self.root).start()
        patch.object(tables, 'read', lambda path: json.loads((self.root/path).read_text())).start()

    def test_default_still_uses_current_pointer_without_writing_it(self):
        path, record, pointers = tables.screening_source()
        self.assertEqual(path, self.current)
        self.assertEqual(record['run_id'], 'current')
        self.assertEqual(pointers, [Path('data/screening/config/current_siting_run.json')])
        self.assertEqual(self.pointer.read_bytes(), self.pointer_before)

    def test_explicit_folder_ignores_even_an_invalid_current_pointer(self):
        self.pointer.write_text('not valid JSON')
        before = self.pointer.read_bytes()
        path, record, pointers = tables.screening_source(self.root/self.reviewed.parent)
        self.assertEqual(path, self.reviewed)
        self.assertEqual(record['run_id'], 'reviewed')
        self.assertEqual(pointers, [])
        self.assertEqual(self.pointer.read_bytes(), before)

    def test_explicit_relative_manifest_does_not_follow_current(self):
        path, record, pointers = tables.screening_source(self.reviewed)
        self.assertEqual(path, self.reviewed)
        self.assertEqual(record['run_id'], 'reviewed')
        self.assertEqual(self.pointer.read_bytes(), self.pointer_before)

    def test_unidentified_or_nonpublic_source_is_rejected(self):
        for record in [{'files': {}, 'public_sources_only': True},
                       {'run_id': 'reviewed', 'files': {}, 'public_sources_only': False}]:
            (self.root/self.reviewed).write_text(json.dumps(record))
            with self.assertRaises(ValueError):
                tables.screening_source(self.reviewed)

    def test_status_reads_selected_raster_and_records_its_true_grid(self):
        import rasterio
        from rasterio.transform import from_origin
        source = self.root/self.reviewed.parent/'wind_status.tif'
        values = tables.np.array([[1, 2], [3, 3]], dtype='uint8')
        with rasterio.open(source, 'w', driver='GTiff', width=2, height=2, count=1,
                           dtype='uint8', crs='EPSG:26917', transform=from_origin(520000, 4905000, 20, 20)) as ds:
            ds.write(values, 1)
        admitted = []
        class Base:
            def admit(inner, path, expected, metadata):
                admitted.append((path, expected, metadata))
                return self.root/path
        builder = tables.ScreenedBuilder.__new__(tables.ScreenedBuilder)
        builder.base = Base()
        builder.screen_path, builder.screen, _ = tables.screening_source(self.reviewed)
        builder.status_metadata = {}
        def sample(path):
            with rasterio.open(path) as ds:
                return ds.read(1)
        builder.sample = sample
        actual, path = builder.status('wind')
        tables.np.testing.assert_array_equal(actual, values)
        self.assertEqual(path, str(self.reviewed.parent/'wind_status.tif'))
        self.assertEqual(admitted[0][1], 'recorded-hash')
        self.assertEqual(builder.status_metadata['wind']['screening_resolution_m'], [20, 20])
        self.assertEqual(self.pointer.read_bytes(), self.pointer_before)

    def test_runner_passes_explicit_source_only_to_table_step(self):
        output = Path('/unused/new-run')
        steps = build_steps(output, self.reviewed)
        self.assertEqual(steps[0][1], ['--output', str(output), '--screening-run', str(self.reviewed)])
        self.assertTrue(all('--screening-run' not in options for _, options in steps[1:]))
        self.assertEqual(build_steps(output)[0][1], ['--output', str(output)])

    def test_readme_describes_actual_wind_and_solar_outcomes(self):
        text = explanation_for({'wind': {'candidate_fragments': 12, 'screening_area_km2': {'potential': 1.2}},
                                'solar': {'candidate_fragments': 0, 'screening_area_km2': {'potential': 0}}})
        self.assertIn('Wind: 12 retained fragments covering 1.2000 km²', text)
        self.assertIn('Solar: no status-3 land remains', text)
        self.assertNotIn('Wind: no status-3', text)
        self.assertNotIn('250 m', text)

    def test_fragment_flags_omit_excluded_pixels_and_keep_uint64_precision(self):
        labels = tables.np.array([[1,1,0],[2,2,0]],dtype='int32')
        bits = tables.np.array([[1,2**60,2],[0,1,2]],dtype='uint64')
        catalog = {key:{'channel':'review','bitmask':str(value),'label':key} for key,value in
                   [('building',1),('excluded_only',2),('high_bit',2**60)]}
        rows = tables.fragment_review_flags(labels,bits,2,catalog)
        self.assertEqual(rows[0]['bits'],str(2**60+1))
        self.assertEqual(rows[0]['keys'],'building; high_bit')
        self.assertEqual(rows[1]['keys'],'building')
        self.assertNotIn('excluded_only',str(rows))


if __name__ == '__main__':
    unittest.main()
