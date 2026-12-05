"""Acceptance checks for truthful scenario-specific explanation text."""
from pathlib import Path
import sys
import unittest
import json
import tempfile
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools/screening'))
from build_regional_review import scenario_wording
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools/clustering'))
import build_screened_report


class ReportScenarioTests(unittest.TestCase):
    def record(self,airport_pixels):
        return {'counts':{'wind':{'exclusion_reasons':{'airport_buffer_10km':airport_pixels}}}}

    def updated_study(self):
        return {'screening_overrides':{'airport_buffer_m':0,'exclude_building_footprints':True,
            'exclude_all_physical_roads':True,'road_representation':'20m_centreline_touched_cells',
            'minimum_fragment_area_m2':0}}

    def test_legacy_assumption_is_preserved_in_legacy_wording(self):
        wording=scenario_wording({},self.record(250000),.0004,100)
        self.assertIn('covers 100.00 km²',wording['airport_message'])
        self.assertIn('Isolated mapped buildings remain nonblocking',wording['method'])
        self.assertIn('Ordinary roads remain nonblocking',wording['method'])
        self.assertEqual(wording['changes'],'')

    def test_updated_rules_replace_stale_nonblocking_claims(self):
        wording=scenario_wording(self.updated_study(),self.record(0),.0004,100)
        self.assertIn('blanket 10 km airport/heliport exclusion is removed',wording['airport_message'])
        self.assertIn('grounds remain excluded for both technologies',wording['airport_message'])
        self.assertIn('nonblocking review flag',wording['airport_message'])
        self.assertIn('including individual houses',wording['method'])
        self.assertIn('no added setback',wording['method'])
        self.assertIn('All physical road classes are excluded',wording['method'])
        self.assertNotIn('Ordinary roads remain nonblocking',wording['method'])
        self.assertNotIn('Isolated mapped buildings remain nonblocking',wording['method'])
        self.assertIn('No minimum-area filter is added',wording['changes'])
        self.assertIn('conservative grid proxy',wording['method'])
        self.assertIn('a cell touched by a building edge can also contain adjacent land',wording['changes'])

    def test_old_buffer_output_cannot_be_reported_as_removed(self):
        with self.assertRaisesRegex(ValueError,'still appears'):
            scenario_wording(self.updated_study(),self.record(1),.0004,100)

    def test_no_unrecorded_road_width_assumption(self):
        study=self.updated_study();study['screening_overrides']['road_representation']='guessed_road_width'
        with self.assertRaisesRegex(ValueError,'explicitly documented'):
            scenario_wording(study,self.record(0),.0004,100)

    def test_no_silent_small_fragment_removal(self):
        study=self.updated_study();study['screening_overrides']['minimum_fragment_area_m2']=10000
        with self.assertRaisesRegex(ValueError,'unfiltered minimum'):
            scenario_wording(study,self.record(0),.0004,100)

    def test_viewer_uses_frozen_choices_and_correct_overlap_warning(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);screen=root/'screen';screen.mkdir()
            (screen/'Study Config.json').write_text(json.dumps(self.updated_study()))
            (root/'live.json').write_text('{}')
            with patch.object(build_screened_report,'ROOT',root):
                notes=build_screened_report.scenario_notes({'screening_run_manifest':'screen/run.json','study_config':'live.json'})
            self.assertTrue(notes['active'])
            self.assertIn('blanket 10 km airport buffer is removed',notes['notice'])
            self.assertIn('mapped buildings and all physical road classes',notes['notice'])
            self.assertIn('building footprints and physical roads are exclusions',notes['overlap_warning'])
            self.assertIn('every touched cell is excluded',notes['boundary_note'])
            self.assertNotIn('may be permitted',notes['overlap_warning'])

    def test_legacy_viewer_does_not_claim_new_footprint_exclusions(self):
        notes=build_screened_report.scenario_notes({})
        self.assertFalse(notes['active'])
        self.assertIn('may be permitted review context',notes['overlap_warning'])


if __name__=='__main__':unittest.main()
